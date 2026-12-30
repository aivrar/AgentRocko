import assert from "node:assert/strict";
import test, { afterEach } from "node:test";

import { createModelWorkspaceRenderers } from "../../src/agent_rocko/ui/model-workspaces.js";

class FakeElement {
  constructor(tagName) {
    this.tagName = String(tagName).toUpperCase();
    this.className = "";
    this.dataset = {};
    this.attributes = {};
    this.children = [];
    this.parentNode = null;
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.rows = 0;
    this.open = false;
    this._text = "";
    this._listeners = new Map();
  }

  set textContent(value) {
    this._text = String(value ?? "");
    this.children = [];
  }

  get textContent() {
    return this._text + this.children.map((child) => child.textContent).join("");
  }

  get classList() {
    const names = () => this.className.split(/\s+/).filter(Boolean);
    return {
      add: (...added) => { this.className = [...new Set([...names(), ...added])].join(" "); },
      remove: (...removed) => { this.className = names().filter((name) => !removed.includes(name)).join(" "); },
      contains: (name) => names().includes(name),
      toggle: (name, force = !names().includes(name)) => {
        this.className = force ? [...new Set([...names(), name])].join(" ") : names().filter((item) => item !== name).join(" ");
        return force;
      }
    };
  }

  get lastElementChild() {
    return this.children.at(-1) ?? null;
  }

  get isConnected() {
    return this.parentNode
      ? this.parentNode.children.includes(this) && this.parentNode.isConnected
      : this.tagName === "MAIN";
  }

  append(...nodes) {
    for (const node of nodes) {
      if (node === null || node === undefined) continue;
      const child = typeof node === "string" ? Object.assign(new FakeElement("span"), { textContent: node }) : node;
      child.parentNode = this;
      this.children.push(child);
    }
  }

  replaceChildren(...nodes) {
    this.children = [];
    this._text = "";
    this.append(...nodes);
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  addEventListener(name, callback) {
    const listeners = this._listeners.get(name) || [];
    listeners.push(callback);
    this._listeners.set(name, listeners);
  }

  dispatch(name) {
    const event = { target: this, preventDefault() {} };
    for (const callback of this._listeners.get(name) || []) callback(event);
  }

  click() {
    if (!this.disabled) this.dispatch("click");
  }

  scrollIntoView(options) {
    this.lastScrollIntoView = options;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector) {
    const all = descendants(this);
    if (/^\[data-[a-z0-9-]+\]$/.test(selector)) {
      const attribute = selector.slice(6, -1);
      const key = attribute.replace(/-([a-z])/g, (_match, letter) => letter.toUpperCase());
      return all.filter((node) => Object.hasOwn(node.dataset, key));
    }
    return all.filter((node) => node.tagName === selector.toUpperCase());
  }
}

class FakeDocument {
  createElement(tagName) {
    return new FakeElement(tagName);
  }
}

function descendants(root) {
  const result = [];
  for (const child of root.children) {
    result.push(child, ...descendants(child));
  }
  return result;
}

function byText(root, tagName, text) {
  return descendants(root).find((node) => node.tagName === tagName.toUpperCase() && node.textContent.includes(text)) ?? null;
}

function fieldControl(root, label) {
  const shell = descendants(root).find((node) => node.tagName === "LABEL" && node.textContent.includes(label));
  assert.ok(shell, `missing field ${label}`);
  return descendants(shell).find((node) => ["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName));
}

function endpointSettings(overrides = {}) {
  return { schema_version: 1, available: true,
    saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] },
    provider_limits: { openrouter: 2 }, credentials: [], ...overrides };
}

function fillEndpoint(root) {
  for (const [label, value] of [["Connection ID", "endpoint:helper"],
    ["Base URL", "https://openrouter.ai/api/v1"], ["Model ID", "test/model"]]) {
    const control = fieldControl(root, label); control.value = value; control.dispatch("input");
  }
}

test("Connections saves explicit DeepSeek Off, keeps it for remote providers and omits it for local ones", async () => {
  let saved;
  let revision=0;
  const state=endpointSettings({provider_limits:{openrouter:2,deepseek:1,lmstudio:1}});
  const t=harness(async (_path,{body})=>{
    if(body.action === "endpoints.status") return state;
    assert.equal(body.action,"endpoints.update");saved=body.route;
    state.saved={...state.saved,revision:++revision,routes:[saved]};
    return {schema_version:1,saved:state.saved};
  });
  const mount=t.renderers.connections();await settle();
  fillEndpoint(t.workspace);
  const provider=fieldControl(t.workspace,"Provider");provider.value="deepseek";provider.dispatch("change");
  const url=fieldControl(t.workspace,"Base URL");url.value="https://api.deepseek.com/v1";url.dispatch("input");
  const reasoning=fieldControl(t.workspace,"Reasoning effort");
  assert.equal(reasoning.disabled,false);reasoning.value="none";reasoning.dispatch("change");
  byText(t.workspace,"button","Save connection").click();await settle();
  assert.equal(saved.reasoning_effort,"none");
  // Reasoning effort applies to any OpenAI-compatible remote endpoint that accepts it.
  provider.value="openrouter";provider.dispatch("change");
  assert.equal(reasoning.disabled,false);assert.equal(reasoning.value,"none");
  url.value="https://openrouter.ai/api/v1";url.dispatch("input");
  byText(t.workspace,"button","Save connection").click();await settle();
  assert.equal(saved.provider_id,"openrouter");assert.equal(saved.reasoning_effort,"none");
  // Local/LM Studio routes never send it: the choice is cleared, disabled and left out of the save.
  provider.value="lmstudio";provider.dispatch("change");
  assert.equal(reasoning.disabled,true);assert.equal(reasoning.value,"");
  url.value="http://127.0.0.1:1234/v1";url.dispatch("input");
  byText(t.workspace,"button","Save connection").click();await settle();
  assert.equal(saved.provider_id,"lmstudio");
  assert.equal(Object.hasOwn(saved,"reasoning_effort"),false);
  mount.dispose();
});

test("Connections exposes guided controls and saves one route without inference", async () => {
  let value = endpointSettings();
  let saved;
  const t = harness(async (_path, { body, readOnly }) => {
    if (body.action === "endpoints.status") { assert.equal(readOnly, true); return value; }
    assert.equal(body.action, "endpoints.update");
    assert.equal(readOnly, false);
    saved = structuredClone(body);
    value = endpointSettings({ saved: { ...value.saved, revision: 1, routes: [body.route] }, restart_required: true });
    return { schema_version: 1, saved: value.saved, apply_mode: "restart_required" };
  });
  const mount = t.renderers.connections();
  await settle();
  assert.equal(fieldControl(t.workspace, "Provider").tagName, "SELECT");
  assert.equal(fieldControl(t.workspace, "Saved credential").tagName, "SELECT");
  assert.equal(fieldControl(t.workspace, "Context tokens").value, "16384");
  assert.match(t.workspace.textContent, /Shared provider limit: 2/);
  fillEndpoint(t.workspace);
  byText(t.workspace, "button", "Save connection").click();
  await settle();
  assert.equal(saved.expected_revision, 0);
  assert.equal(saved.route.context_tokens, 16384);
  assert.equal(saved.route.capacity, 1);
  assert.equal(saved.route.timeout_seconds, 120);
  assert.equal(saved.route.credential_ref, null);
  assert.match(t.workspace.textContent, /waiting for a restart/);
  assert.match(t.workspace.textContent, /Connection saved/);
  assert.equal(fieldControl(t.workspace, "Connection ID").value, "endpoint:helper");
  assert.deepEqual(t.notices, []);
  mount.dispose();
});

test("Connections reports a live addition without asking to restart", async () => {
  let value = endpointSettings();
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    assert.equal(body.action, "endpoints.update");
    value = endpointSettings({ saved: { ...value.saved, revision: 1, routes: [body.route] },
      loaded_revision: 1, restart_required: false, apply_mode: "additive_live" });
    return { schema_version: 1, saved: value.saved, apply_mode: "additive_live" };
  });
  const mount = t.renderers.connections();
  await settle();
  fillEndpoint(t.workspace);
  byText(t.workspace, "button", "Save connection").click();
  await settle();
  assert.match(t.workspace.textContent, /Available for future requests/);
  assert.match(t.workspace.textContent, /Saved connections match the running configuration/);
  assert.doesNotMatch(t.workspace.textContent, /waiting for a restart/);
  assert.deepEqual(t.notices, []);
  mount.dispose();
});

test("Connections keeps draft controls and original revision across refresh and product updates", async () => {
  let value = endpointSettings();
  let attempted;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    attempted = structuredClone(body);
    throw Object.assign(new Error("Settings changed; review newer values"), { code: "models.endpoints.conflict" });
  });
  const mount = t.renderers.connections();
  await settle(); fillEndpoint(t.workspace);
  const modelControl = fieldControl(t.workspace, "Model ID");
  value = endpointSettings({ saved: { ...value.saved, revision: 2 } });
  mount.onProductState({});
  byText(t.workspace, "button", "Refresh").click();
  await settle();
  assert.equal(fieldControl(t.workspace, "Model ID"), modelControl);
  assert.equal(modelControl.value, "test/model");
  byText(t.workspace, "button", "Save connection").click();
  await settle();
  assert.equal(attempted.expected_revision, 0);
  assert.match(t.workspace.textContent, /review newer values/);
  assert.equal(modelControl.value, "test/model");
  mount.dispose();
});

test("Connections checks an uncertain save with the same exact request", async () => {
  const writes = [];
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return endpointSettings();
    writes.push(structuredClone(body));
    throw new Error("Connection lost");
  });
  const mount = t.renderers.connections();
  await settle(); fillEndpoint(t.workspace);
  byText(t.workspace, "button", "Save connection").click();
  await settle();
  assert.equal(fieldControl(t.workspace, "Model ID").disabled, true);
  assert.match(t.workspace.textContent, /Save outcome needs checking/);
  byText(t.workspace, "button", "Check save").click();
  await settle();
  assert.equal(writes.length, 2);
  assert.deepEqual(writes[1], writes[0]);
  mount.dispose();
});

test("Connections reports startup precedence and ignores a response after disposal", async () => {
  let deliver;
  const t = harness(async () => new Promise((resolve) => { deliver = resolve; }));
  const mount = t.renderers.connections();
  mount.dispose();
  const before = t.workspace.textContent;
  deliver(endpointSettings({ source: "startup_override", restart_required: true }));
  await settle();
  assert.equal(t.workspace.textContent, before);
  const live = harness(async () => endpointSettings({ source: "startup_override", restart_required: true }));
  const second = live.renderers.connections();
  await settle();
  assert.match(live.workspace.textContent, /startup configuration overrides saved connections/);
  second.dispose();
});

test("Connections retains a rejected removal message until the user refreshes", async () => {
  const route = { route_ref: "endpoint:saved", provider_id: "openrouter", endpoint: "https://openrouter.ai/api/v1",
    model: "test/model", privacy: "remote_allowed", context_tokens: 8192, capacity: 1, timeout_seconds: 120, credential_ref: null };
  let reads = 0;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") {
      reads += 1;
      return endpointSettings({ saved: { revision: 1, routes: [route] } });
    }
    assert.equal(body.action, "endpoints.remove");
    throw Object.assign(new Error("Settings changed; refresh before removing"), { code: "models.endpoints.conflict" });
  });
  const mount = t.renderers.connections();
  await settle();
  const picker = fieldControl(t.workspace, "Saved connection");
  picker.value = route.route_ref; picker.dispatch("change");
  byText(t.workspace, "button", "Remove saved connection").click();
  await settle();
  assert.equal(reads, 1);
  assert.match(t.workspace.textContent, /Settings changed; refresh before removing/);
  mount.dispose();
});

async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function keyInput(root, name, value) {
  const input = descendants(root).find(node => node.attributes["aria-label"] === name);
  assert.ok(input, `missing key control ${name}`);
  if (value !== undefined) { input.value = value; input.dispatch("input"); }
  return input;
}

function harnessSettingsStatus(revision = 0, settings = { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }) {
  return endpointSettings({ running_provider_limits: { openrouter: 2 }, harness: {
    saved: { revision, settings, sha256: "e".repeat(64) }, loaded: null, overridden: [], restart_required: revision > 0, error: null } });
}

test("Connections edits guided CLI and shared limits without changing running work", async () => {
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    assert.equal(body.action, "endpoints.harness_save");
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  keyInput(t.workspace, "Provider to limit", "openrouter");
  byText(t.workspace, "button", "Add provider limit").click();
  keyInput(t.workspace, "openrouter requests", "3");
  const coding = keyInput(t.workspace, "Coding CLI"); coding.value = "codex_cli"; coding.dispatch("change");
  keyInput(t.workspace, "Coding model", "configured-default");
  const reasoning = keyInput(t.workspace, "Coding reasoning"); reasoning.value = "medium"; reasoning.dispatch("change");
  keyInput(t.workspace, "Coding context tokens", "16384");
  const tier = keyInput(t.workspace, "Coding service tier"); tier.value = "fast"; tier.dispatch("change");
  keyInput(t.workspace, "Coding timeout (seconds)", "90");
  const review = keyInput(t.workspace, "Review CLI"); review.value = "grok_cli"; review.dispatch("change");
  keyInput(t.workspace, "Review CLI turns", "8");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.expected_revision, 0);
  assert.equal(saved.settings.provider_limits.openrouter, 3);
  assert.equal(saved.settings.cli.worker.reasoning_effort, "medium");
  assert.equal(saved.settings.cli.worker.context_tokens, 16384);
  assert.equal(saved.settings.cli.worker.service_tier, "fast");
  assert.equal(saved.settings.cli.worker.timeout_seconds, 90);
  assert.equal(saved.settings.cli.reviewer.max_turns, 8);
  assert.match(t.workspace.textContent, /waiting for a restart/);
  assert.match(t.workspace.textContent, /Running limit: 2/);
  assert.deepEqual(t.notices, []);
  mount.dispose();
});

test("Connections shows the paid reviewer backup switch, on by default, and saves it only when off", async () => {
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const paid = keyInput(t.workspace, "Paid routes may back up reviewers");
  assert.equal(paid.value, "");  // On, the default.
  paid.value = "off"; paid.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.paid_reviewer_backups, false);
  assert.equal(keyInput(t.workspace, "Paid routes may back up reviewers").value, "off");
  const on = keyInput(t.workspace, "Paid routes may back up reviewers"); on.value = ""; on.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "paid_reviewer_backups"), false);  // On is the default, left out.
  mount.dispose();
});

test("Connections shows the safety self-build switch, waiting by default, and saves it only when on", async () => {
  // G1 (Source161): the user's default is "Wait for me".
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Self-builds that change safety checks";
  const safety = keyInput(t.workspace, label);
  assert.equal(safety.value, "");  // Wait for me, the default.
  safety.value = "auto"; safety.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.safety_self_install, true);
  assert.equal(keyInput(t.workspace, label).value, "auto");
  const wait = keyInput(t.workspace, label); wait.value = ""; wait.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "safety_self_install"), false);  // Waiting is the default, left out.
  mount.dispose();
});

test("Connections shows the CLI cache reuse switch, on by default, and saves it only when off", async () => {
  // Source173: the user (2026-11-04) wanted it on by default, as a setting.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Reuse a CLI's cache between calls";
  const reuse = keyInput(t.workspace, label);
  assert.equal(reuse.value, "");  // On, the default.
  reuse.value = "off"; reuse.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.cli_cache_sessions, false);
  assert.equal(keyInput(t.workspace, label).value, "off");
  const on = keyInput(t.workspace, label); on.value = ""; on.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "cli_cache_sessions"), false);  // On is the default, left out.
  mount.dispose();
});

test("Connections lists the folders Rocko may copy from, empty by default", async () => {
  // Source179: the person's list of folders; semicolons separate, duplicates drop, empty is left out.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Folders Rocko may copy from";
  const folders = keyInput(t.workspace, label);
  assert.equal(folders.value, "");
  folders.value = "E:\\work\\repo; E:\\My Projects\\game;E:\\work\\repo"; folders.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.deepEqual(saved.settings.copy_from_folders, ["E:\\work\\repo", "E:\\My Projects\\game"]);
  const empty = keyInput(t.workspace, label); empty.value = " ; "; empty.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "copy_from_folders"), false);
  mount.dispose();
});

test("Connections shows the Full auto copy-in switch, on by default, and saves it only when off", async () => {
  // Source175: the user (2026-11-04) chose "Copy in freely", as a setting.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Full auto may copy files in";
  const copy = keyInput(t.workspace, label);
  assert.equal(copy.value, "");  // On, the default.
  copy.value = "off"; copy.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.full_auto_copy_in, false);
  const on = keyInput(t.workspace, label); on.value = ""; on.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "full_auto_copy_in"), false);  // On is the default, left out.
  mount.dispose();
});

test("Connections shows the follow-up switch, on by default, applying right away, and saves it only when off", async () => {
  // Source309a (auditor item 1 part A): "Rocko may start follow-up work by itself", read live by each start_change.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Rocko may start follow-up work by itself";
  const follow = keyInput(t.workspace, label);
  assert.equal(follow.value, "");  // On, the default.
  assert.ok(t.workspace.textContent.includes("Rocko can change it too when you ask, as any setting. Applies right away; no restart needed."));
  follow.value = "off"; follow.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.full_auto_follow_ups, false);
  const on = keyInput(t.workspace, label);
  assert.equal(on.value, "off");  // The saved off shows as off.
  on.value = ""; on.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "full_auto_follow_ups"), false);  // On is the default, left out.
  mount.dispose();
});

test("Connections shows the fast path switch, on by default, and saves it only when off", async () => {
  // Source196: small changes may skip the separate reviewer; the user can turn that off.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Small tasks may skip the reviewer";
  const fast = keyInput(t.workspace, label);
  assert.equal(fast.value, "");  // On, the default.
  fast.value = "off"; fast.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.fast_path, false);
  const on = keyInput(t.workspace, label); on.value = ""; on.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "fast_path"), false);  // On is the default, left out.
  mount.dispose();
});

test("Connections shows the backup hold and routing update switches and saves them in the server's form", async () => {
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  assert.equal(keyInput(t.workspace, "Logins kept out of backups").value, "");
  assert.equal(keyInput(t.workspace, "Model routing updates").value, "");
  keyInput(t.workspace, "Logins kept out of backups", "  openai.codex-cli groq openai.codex-cli ");
  const routing = keyInput(t.workspace, "Model routing updates"); routing.value = "manual"; routing.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.deepEqual(saved.settings.backup_held_providers, ["groq", "openai.codex-cli"]);
  assert.equal(saved.settings.manual_routing_updates, true);
  assert.equal(keyInput(t.workspace, "Logins kept out of backups").value, "groq openai.codex-cli");
  keyInput(t.workspace, "Logins kept out of backups", " ");
  const back = keyInput(t.workspace, "Model routing updates"); back.value = ""; back.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "backup_held_providers"), false);  // Defaults are left out.
  assert.equal(Object.hasOwn(saved.settings, "manual_routing_updates"), false);
  mount.dispose();
});

test("Connections keeps an uncertain harness save exact and prevents overlapping edits", async () => {
  const writes = [];
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return harnessSettingsStatus();
    writes.push(structuredClone(body)); throw new Error("transport lost");
  });
  const mount = t.renderers.connections(); await settle();
  keyInput(t.workspace, "Background worker slots", "2");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(keyInput(t.workspace, "Background worker slots").disabled, true);
  assert.equal(byText(t.workspace, "button", "Reload saved harness settings").disabled, true);
  assert.equal(byText(t.workspace, "button", "Save connection").disabled, true);
  byText(t.workspace, "button", "Check harness save").click(); await settle();
  assert.equal(writes.length, 2); assert.deepEqual(writes[1], writes[0]);
  mount.dispose();
});

test("Connections preserves a stale harness draft until explicit reload", async () => {
  let value = harnessSettingsStatus();
  let attempted;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    attempted = structuredClone(body);
    throw Object.assign(new Error("Refresh and review harness settings"), { code: "models.endpoints.conflict" });
  });
  const mount = t.renderers.connections(); await settle();
  keyInput(t.workspace, "Background worker slots", "3");
  value = harnessSettingsStatus(2, { ...value.harness.saved.settings, background_slots: 4 });
  byText(t.workspace, "button", "Refresh").click(); await settle();
  assert.equal(keyInput(t.workspace, "Background worker slots").value, "3");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(attempted.expected_revision, 0);
  byText(t.workspace, "button", "Reload saved harness settings").click(); await settle();
  assert.equal(keyInput(t.workspace, "Background worker slots").value, "4");
  mount.dispose();
});

test("Connections stores and removes a key by exact version without restoring the secret", async () => {
  let credentials = [];
  const writes = [];
  const t = harness(async (_path, { body, readOnly }) => {
    if (body.action === "endpoints.status") return endpointSettings({ credentials });
    assert.equal(readOnly, false);
    writes.push(structuredClone(body));
    if (body.action === "endpoints.credential_save") {
      credentials = [{ credential_ref: "openrouter:qa", provider: "openrouter", nickname: "qa",
        base_url: body.base_url, version: "b".repeat(32) }];
      return { schema_version: 1, secret_included: false, credential: credentials[0] };
    }
    assert.equal(body.action, "endpoints.credential_remove");
    credentials = [];
    return { schema_version: 1, secret_included: false, removed: true };
  });
  const mount = t.renderers.connections();
  await settle();
  assert.equal(keyInput(t.workspace, "API key").type, "password");
  keyInput(t.workspace, "Key name", "qa"); keyInput(t.workspace, "API key", "synthetic-qa-secret");
  byText(t.workspace, "button", "Save key").click();
  assert.equal(keyInput(t.workspace, "API key").value, "");
  await settle();
  assert.equal(writes[0].expected_version, null);
  assert.equal(writes[0].secret, "synthetic-qa-secret");
  assert.equal(keyInput(t.workspace, "Key to manage").value, "openrouter:qa");
  assert.equal(keyInput(t.workspace, "Key provider").disabled, true);
  assert.match(t.workspace.textContent, /Key saved.*Restart Rocko/);
  assert.equal(t.workspace.textContent.includes("synthetic-qa-secret"), false);
  byText(t.workspace, "button", "Remove key").click(); await settle();
  assert.deepEqual(writes[1], { action: "endpoints.credential_remove", credential_ref: "openrouter:qa", expected_version: "b".repeat(32) });
  assert.equal(keyInput(t.workspace, "Key to manage").value, "");
  assert.deepEqual(t.notices, []);
  mount.dispose();
});

test("Connections preserves the original key version across refresh and requires review on conflict", async () => {
  let version = "1788969542222222222";
  const writes = [];
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return endpointSettings({ credentials: [{
      credential_ref: "openrouter:qa", provider: "openrouter", nickname: "qa",
      base_url: "https://openrouter.ai/api/v1", version }] });
    writes.push(structuredClone(body));
    throw Object.assign(new Error("stale key"), { code: "models.endpoints.conflict" });
  });
  const mount = t.renderers.connections(); await settle();
  const picker = keyInput(t.workspace, "Key to manage"); picker.value = "openrouter:qa"; picker.dispatch("change");
  keyInput(t.workspace, "API key", "synthetic-replacement");
  assert.equal(byText(t.workspace, "button", "Remove key").disabled, true);
  version = "c".repeat(32);
  byText(t.workspace, "button", "Refresh").click(); await settle();
  byText(t.workspace, "button", "Save key").click(); await settle();
  assert.equal(writes[0].expected_version, "1788969542222222222");
  assert.match(t.workspace.textContent, /Refresh and reselect/);
  assert.equal(keyInput(t.workspace, "API key").value, "");
  picker.dispatch("change");
  byText(t.workspace, "button", "Remove key").click(); await settle();
  assert.equal(writes[1].expected_version, "c".repeat(32));
  mount.dispose();
});

test("Connections clears a suspended key and ignores a late save after resuming", async () => {
  let finish, signal;
  const t = harness(async (_path, options) => {
    if (options.body?.action === "endpoints.status") return endpointSettings();
    signal = options.signal;
    return new Promise(resolve => { finish = resolve; });
  });
  const mount = t.renderers.connections(); await settle();
  keyInput(t.workspace, "Key name", "qa"); keyInput(t.workspace, "API key", "synthetic-old");
  byText(t.workspace, "button", "Save key").click();
  mount.suspend(); assert.equal(signal.aborted, true);
  assert.equal(keyInput(t.workspace, "API key").value, "");
  mount.resume(); await settle();
  keyInput(t.workspace, "API key", "synthetic-new");
  finish({ schema_version: 1, secret_included: false, credential: { credential_ref: "openrouter:qa", version: "d".repeat(32) } });
  await settle();
  assert.equal(keyInput(t.workspace, "API key").value, "synthetic-new");
  assert.equal(t.workspace.textContent.includes("Key saved."), false);
  mount.dispose(); assert.equal(keyInput(t.workspace, "API key").value, "");
});

function catalog(models = [{
  id: "agent-rocko.default",
  object: "model",
  created: 0,
  owned_by: "agent-rocko",
  route_kind: "canonical",
  route_ref: null,
  served_model: "worker-model"
}]) {
  return { schema_version: 1, models };
}

function modelCapabilityCatalog({
  availability = "available",
  acceptsRequests = true,
  authorized = true,
  reason = null
} = {}) {
  return {
    schema_version: 1,
    api_version: "v1",
    capabilities: [{
      capability_id: "models.catalog",
      authorized,
      status: {
        availability,
        lifecycle_state: acceptsRequests ? "ready" : "not_bound",
        accepts_requests: acceptsRequests,
        reason
      }
    }]
  };
}

function preset(overrides = {}) {
  return {
    preset_id: "local.vllm-throughput",
    version: "1.0.0",
    preset_ref: "local.vllm-throughput@1.0.0",
    display_name: "Local vLLM throughput",
    description: "Qualified local throughput runtime.",
    component_ids: ["inference.vllm"],
    supported_roles: ["worker"],
    selection_capabilities: ["inference.vllm"],
    model_binding: "caller_supplied",
    selection_priority: 5,
    components: [],
    shared_dependency_groups: [],
    qualification_state: "qualified",
    qualification_blockers: [],
    installation_state: "installed",
    request_ready: false,
    request_readiness_reason: "A model is not bound.",
    ...overrides
  };
}

function presets(items = [preset()]) {
  return {
    schema_version: "1.0.0",
    catalog_id: "agent-rocko.inference-fleet-presets/1",
    catalog_fingerprint: "a".repeat(64),
    component_catalog_fingerprint: "b".repeat(64),
    compatibility_fingerprint: "c".repeat(64),
    selection_algorithm_version: "1.0.0",
    component_state_revision: 1,
    component_state_change_token: "components:test",
    component_catalog_changed: false,
    preset_count: items.length,
    presets: items,
    executes_commands: false,
    mutates_state: false,
    starts_models: false
  };
}

function hubDownloads(downloads = []) {
  return {
    schema_version: 1,
    downloads,
    returned: downloads.length,
    active: downloads.filter((item) => ["queued", "downloading"].includes(item.status)).length,
    queue_depth: 0,
    queue_max: 64,
    worker_count: 2,
    single_copy_shared_cache: true
  };
}

function hubInventory(models = []) {
  return {
    schema_version: 1,
    models,
    returned: models.length,
    has_more: false,
    single_copy_shared_cache: true
  };
}

function hubSearchResult() {
  return {
    schema_version: 1,
    query: "Qwen3.8 27B",
    model_type: "gguf",
    sort: "downloads",
    returned: 1,
    source: "live_huggingface",
    models: [{
      repository_id: "bartowski/Qwen3.8-27B-GGUF",
      revision: null,
      author: "bartowski",
      downloads: 100,
      likes: 10,
      pipeline_tag: "text-generation",
      gated: false,
      last_modified: "",
      tags: ["gguf"]
    }]
  };
}

function hubRepository() {
  return {
    schema_version: 1,
    repository_id: "bartowski/Qwen3.8-27B-GGUF",
    revision: "1".repeat(40),
    gated: false,
    private: false,
    downloads: 100,
    likes: 10,
    pipeline_tag: "text-generation",
    model_type: "qwen3_5",
    architecture: "Qwen3_5ForConditionalGeneration",
    gguf_architecture: "qwen35",
    architecture_variant: "dense",
    file_count: 1,
    source: "exact_huggingface_repository",
    files: [{
      filename: "Qwen3.8-27B-Q4_K_M.gguf",
      size_bytes: 17_772_537_440,
      sha256: "2".repeat(64),
      kind: "gguf"
    }]
  };
}

function hubPlan() {
  return {
    schema_version: 1,
    plan_kind: "huggingface_files",
    repository_id: "bartowski/Qwen3.8-27B-GGUF",
    revision: "1".repeat(40),
    files: hubRepository().files,
    file_count: 1,
    known_total_bytes: 17_772_537_440,
    unknown_size_count: 0,
    single_copy_shared_cache: true,
    automatic_load: false,
    automatic_engine_install: false,
    plan_sha256: "3".repeat(64)
  };
}

function hubDownloadEntry(status = "queued") {
  return {
    download_id: "hub-download-test",
    batch_id: "hub-batch-test",
    status,
    repository_id: "bartowski/Qwen3.8-27B-GGUF",
    revision: "1".repeat(40),
    filename: "Qwen3.8-27B-Q4_K_M.gguf",
    kind: "gguf",
    expected_size: 17_772_537_440,
    bytes_downloaded: 0,
    sha256: null,
    binding: null,
    error: null,
    last_log: null,
    log_tail: [],
    created_at: 1,
    started_at: null,
    finished_at: null,
    private_path_exposed: false
  };
}

function fleetStatus() {
  return {
    schema_version: 1,
    projection_id: "agent-rocko.inference-fleet-status/1",
    source_fingerprints: {},
    projection_sha256: "d".repeat(64),
    request_readiness_state: "no_request_ready_capacity_observed",
    engine_presets: {
      catalog_fingerprint: "a".repeat(64),
      component_state_change_token: "components:test",
      preset_count: 1,
      qualification_counts: { qualified: 1 },
      installation_counts: { installed: 1 },
      presets: [preset()]
    },
    configured_model_routes: [],
    configured_model_route_count: 0,
    model_route_status_count: 0,
    unmatched_model_route_status_count: 0,
    private_workers: [],
    private_worker_count_in_page: 0,
    private_worker_revision: null,
    private_workers_have_more: false,
    request_ready_private_worker_count: 0,
    resources: {
      authority_available: true,
      broker_id: "broker",
      revision: 1,
      active_count: 0,
      total_resources: {
        cpu_millicores: 8000,
        ram_bytes: 32 * 1024 ** 3,
        process_slots: 16,
        io_read_bytes_per_second: 0,
        io_write_bytes_per_second: 0,
        network_receive_bytes_per_second: 0,
        network_send_bytes_per_second: 0,
        vram_bytes_by_device: { "GPU-11111111-2222-3333-4444-555555555555": 24 * 1024 ** 3 },
        provider_slots_by_provider: {}
      },
      reserved_resources: {
        cpu_millicores: 0,
        ram_bytes: 0,
        process_slots: 0,
        io_read_bytes_per_second: 0,
        io_write_bytes_per_second: 0,
        network_receive_bytes_per_second: 0,
        network_send_bytes_per_second: 0,
        vram_bytes_by_device: {},
        provider_slots_by_provider: {}
      },
      reservation_pressure: {
        state: "nominal",
        maximum_reserved_ratio_millionths: 0,
        basis: "active_h2_reservations_over_total_budget",
        live_usage_included: false
      },
      active_leases: [],
      active_leases_have_more: false,
      queue_pressure_state: "unavailable_no_queue_projection"
    },
    global_scheduler_waiting: {
      authority_available: false,
      reason: "global_scheduler_projection_not_configured",
      broker_queue_available: false,
      performs_admission: false,
      mutates_state: false
    },
    known_incomplete_dimensions: ["global_resource_broker_live_queue_pressure"],
    secrets_included: false,
    private_endpoints_included: false,
    active_health_probes_performed: false,
    executes_commands: false,
    mutates_state: false,
    starts_models: false,
    reserves_resources: false
  };
}

function teamCatalog(configuredRoutes = []) {
  return {
    schema_version: "1.0.0",
    catalog_id: "agent-rocko.inference-team-specs/1",
    catalog_fingerprint: "6".repeat(64),
    fleet_catalog_fingerprint: "a".repeat(64),
    component_state_change_token: "components:test",
    team_spec_count: 1,
    team_specs: [{
      team_spec_id: "general.single-worker",
      version: "1.0.0",
      team_spec_ref: "general.single-worker@1.0.0",
      display_name: "Single worker team",
      description: "One bounded worker for UI contract coverage.",
      topology: "single",
      completion_authority_role_id: "worker",
      reviewer_independence_required: false,
      default_max_parallel_tasks: 1,
      roles: [{
        role_id: "worker",
        role_kind: "worker",
        min_count: 1,
        default_count: 1,
        max_count: 1,
        coordinator: true,
        independent: false,
        required_engine_capabilities: ["inference.local"],
        required_product_capabilities: ["harness.operations"],
        preferred_preset_ids: ["local.vllm-throughput"],
        model_binding: "caller_supplied",
        route_binding: "caller_supplied_or_planned",
        resource_binding: "caller_supplied_for_new_route",
        compatible_preset_candidates: [],
        qualified_engine_candidate_available: true
      }],
      edges: [],
      qualification_state: "qualified_structure",
      product_capability_declarations_verified: true,
      request_ready: false,
      request_readiness_reason: "Reusable topology does not bind live routes, models, or resources"
    }],
    configured_model_routes: configuredRoutes,
    configured_model_route_count: configuredRoutes.length,
    live_logical_teams_included: false,
    secrets_included: false,
    executes_commands: false,
    mutates_state: false,
    starts_models: false
  };
}

function teamPlan() {
  return {
    schema_version: 1,
    plan_id: "team-plan-test",
    plan_sha256: "7".repeat(64),
    status: "review_ready",
    team_spec_ref: "general.single-worker@1.0.0",
    team_name: "Single worker team",
    completion_authority_role_id: "worker",
    reviewer_independence_required: false,
    roles: [{
      role_id: "worker",
      role_kind: "worker",
      count: 1,
      binding_mode: "adopt_existing_route",
      blockers: []
    }],
    blockers: [],
    approvals_required: [],
    warnings: ["Route availability is leased at dispatch time"],
    summary: {
      role_groups: 1,
      seats: 1,
      existing_route_groups: 1,
      new_route_groups: 0,
      blocker_count: 0,
      approval_count: 0
    },
    apply_available: true,
    apply_gap: null,
    plan_persisted: false,
    executes_commands: false,
    mutates_state: false,
    installs_components: false,
    starts_models: false,
    reserves_resources: false,
    creates_logical_team: false
  };
}

function teamAdoption(state = "active") {
  return {
    schema_version: 1,
    adoption_id: "inference-team-test",
    generation: 1,
    state,
    plan_id: "team-plan-test",
    plan_sha256: "7".repeat(64),
    team_spec_ref: "general.single-worker@1.0.0",
    team_name: "Single worker team",
    team_id: "logical-team-test",
    logical_team: { present: state !== "released", drift: [] },
    capsules: [{
      capsule_id: "inference-capsule-test",
      role_id: "worker",
      role_kind: "worker",
      seat: 0,
      coordinator: true,
      route_ref: "local.test",
      harness_routing: {},
      state: state === "released" ? "cancelled" : "available",
      drift: []
    }],
    routes: [{
      route_ref: "local.test",
      configured_state: "configured_exact",
      drift: [],
      owned_by_adoption: false,
      endpoint_included: false,
      active_health_state: "not_observed"
    }],
    capabilities: [],
    request_readiness_state: state === "released" ? "released" : "configured_unverified",
    drift: [],
    failure_code: null,
    rollback_incomplete_owned_ids: [],
    created_at_ns: 1,
    applied_at_ns: 2,
    released_at_ns: state === "released" ? 3 : null,
    replayed: false,
    adopted_routes_owned: false,
    active_health_probes_performed: false,
    private_endpoints_included: false,
    mutates_state: false
  };
}

function route(overrides = {}) {
  return {
    schema_version: 1,
    instance_id: "model-1",
    route_ref: "local.model-1",
    state: "ready",
    published: true,
    configuration_sha256: "e".repeat(64),
    engine: "vllm",
    runtime_build: "vllm",
    served_model_id: "model-1",
    supported_roles: ["worker"],
    capacity: 1,
    active_invocation_count: 0,
    available_capacity: 1,
    queued_invocation_count: 0,
    queueing_enabled: false,
    capacity_state: "available",
    context_tokens: 32768,
    gpu_uuids: ["GPU-11111111-2222-3333-4444-555555555555"],
    runtime_identity_sha256: "f".repeat(64),
    model_content_identity_sha256: "1".repeat(64),
    worker_generation: 1,
    worker_state: "loaded",
    contained_process_count: 1,
    active_health: true,
    failure_code: null,
    created_at_ns: 1,
    updated_at_ns: 2,
    loaded_at_ns: 2,
    released_at_ns: null,
    automatic_download: false,
    automatic_install: false,
    private_endpoint_exposed: false,
    operation_log_failure_count: 0,
    last_operation_log_failure_type: null,
    ...overrides
  };
}

function loadPlan(configuration) {
  const llama = configuration.engine === "llama_cpp";
  return {
    schema_version: 1,
    plan_id: `model-load-plan-${"2".repeat(24)}`,
    status: "review_ready",
    configuration,
    configuration_sha256: "3".repeat(64),
    runtime: {
      component_id: llama ? "inference.llama-cpp.stock" : "inference.vllm",
      engine: configuration.engine,
      runtime_build: configuration.runtime_build,
      version_ref: "v1",
      runtime_identity_sha256: "4".repeat(64)
    },
    model: {
      binding: configuration.model_binding,
      content_identity_sha256: "5".repeat(64),
      size_bytes: 1024,
      ...(configuration.draft_model_binding ? { draft: { binding: configuration.draft_model_binding,
        content_identity_sha256: "7".repeat(64), size_bytes: 512 }, total_size_bytes: 1536 } : {})
    },
    effects: ["reserve_global_resources", "start_exact_contained_process"],
    loopback_endpoint: { host: "127.0.0.1", port: configuration.port },
    automatic_download: false,
    automatic_install: false,
    shell: false,
    plan_sha256: "6".repeat(64),
    confirmation_required: true,
    executes_effects: false,
    resource_advice: {advisory_only:true,memory_peak_estimate:null,model_file_bytes:1024,
      context_tokens:configuration.context_tokens,sequence_capacity:configuration.capacity,
      request_context_tokens:llama ? Math.floor(configuration.context_tokens/configuration.capacity) : configuration.context_tokens,
      configured_token_slots:(llama ? Math.floor(configuration.context_tokens/configuration.capacity) : configuration.context_tokens)*configuration.capacity,cpu_thread_budget:2,
      notes:["File size is not peak RAM or VRAM."]}
  };
}

class FakeApplicationClient {
  constructor(handler) {
    this.calls = [];
    this.handler = handler;
  }

  async invoke(path, options) {
    this.calls.push({ path, options });
    // GC: Connections also reads the Windows guardian's start options; those have their own tests.
    if (options?.body?.action === "endpoints.guardian_options") return { available: false, reason: "Not in this test." };
    return this.handler(path, options);
  }
}

// Every mounted workspace is disposed after its test, so a failing assertion cannot leave a
// mounted workspace's refresh timer running and keep the test process alive.
const openMounts = new Set();
afterEach(() => {
  for (const mount of openMounts) mount?.dispose?.();
  openMounts.clear();
});

function tracked(renderers) {
  return Object.freeze(Object.fromEntries(Object.entries(renderers).map(([name, render]) => [name, (...args) => {
    const mount = render(...args);
    openMounts.add(mount);
    return mount;
  }])));
}

function harness(
  handler,
  componentOffers = [],
  capabilityCatalog = modelCapabilityCatalog(),
  storage = null,
  consumeModelSearch = null,
  consumeModelSource = null,
  consumeModelUrl = null
) {
  const workspace = new FakeElement("main");
  const application = new FakeApplicationClient(handler);
  const apiCalls = [];
  const errors = [];
  const notices = [];
  const navigation = [];
  const renderers = tracked(createModelWorkspaceRenderers({
    panel: () => workspace,
    applicationClient: application,
    apiClient: {
      async discover(options) {
        apiCalls.push(options);
        return capabilityCatalog;
      }
    },
    componentsClient: { firstRun: async () => ({ offers: componentOffers }) },
    navigate(...args) { navigation.push(args); },
    makeIdentity: (prefix) => `${prefix}-test-id`,
    notify: (message) => notices.push(message),
    reportError: (context, error) => errors.push({ context, error }),
    storage,
    consumeModelSearch,
    consumeModelSource,
    consumeModelUrl,
    documentRef: new FakeDocument()
  }));
  return { workspace, application, apiCalls, errors, notices, navigation, renderers };
}

test("LM Studio starts without network discovery and exposes configured load controls", async () => {
  const options = {
    available: true, sdk_version: "1.5.0", unsupported_options: {},
    config_schema: { properties: { contextLength: { type: "integer", minimum: 512, maximum: 32768 },
      gpu: { type: "object", properties: { ratio: { anyOf: [{ type: "number" }] } } } } },
    resource_budget: { total: { vram_bytes_by_device: { "GPU-example": 12 * 1024 ** 3 } } }
  };
  const calls = [];
  const t = harness(async (_path, { body }) => {
    calls.push(body.action);
    if (body.action === "lmstudio.options") return options;
    if (body.action === "lmstudio.status") return { instances: [] };
    if (body.action === "lmstudio.inventory") return { downloaded: [{ modelKey: "small", displayName: "Small", type: "llm", maxContextLength: 4096 }] };
    throw new Error("Unexpected effect");
  });
  const mount = t.renderers.lmstudio();
  await settle();
  assert.deepEqual(calls, ["lmstudio.options", "lmstudio.status"]);
  assert.equal(byText(t.workspace, "button", "Load model").disabled, true);
  byText(t.workspace, "button", "Find models").click();
  await settle();
  const model = fieldControl(t.workspace, "Downloaded model");
  model.value = "small"; model.dispatch("change");
  await settle();
  assert.equal(fieldControl(t.workspace, "Context length").value, "4096");
  assert.equal(fieldControl(t.workspace, "GPU offload").value, "off");
  const offload = fieldControl(t.workspace, "GPU offload");
  assert.equal(offload.tagName, "SELECT");
  assert.deepEqual(offload.children.map((option) => option.textContent), ["CPU only", "Full GPU", "Automatic", "Custom"]);
  const percentage = fieldControl(t.workspace, "GPU layers (%)");
  assert.equal(percentage.parentNode.hidden, true);
  offload.value = "custom"; offload.dispatch("change");
  assert.equal(percentage.parentNode.hidden, false);
  offload.value = "off"; offload.dispatch("change");
  assert.equal(percentage.parentNode.hidden, true);
  assert.match(t.workspace.textContent, /stable GPU UUIDs/);
  mount.dispose();
  assert.equal(t.notices.length, 0);
});

test("LM Studio manual cleanup requires a note and remote-stop confirmation", async () => {
  const calls = [];
  let released = false;
  const t = harness(async (_path, {body}) => {
    if (body.action === "lmstudio.options") return {available:true, config_schema:{properties:{}},
      resource_budget:{total:{vram_bytes_by_device:{}}}};
    if (body.action === "lmstudio.status") return {instances:[{instance_id:"owned", command_key:"load-1",
      state:released ? "released" : "uncertain", snapshot:null, active_requests:0,
      request:{model_key:"small", config:{contextLength:16384}}}]};
    if (body.action === "lmstudio.release_interrupted") { calls.push(body); released = true; return {instance:{state:"released"}}; }
    throw new Error("Unexpected effect");
  });
  const mount = t.renderers.lmstudio();
  await settle();
  const release = byText(t.workspace, "button", "Release reservation");
  assert.equal(byText(t.workspace, "button", "Unload").disabled, true);
  assert.equal(release.disabled, true);
  const note = fieldControl(t.workspace, "How was the load stopped?");
  note.value = "Fully restarted LM Studio"; note.dispatch("input");
  assert.equal(release.disabled, true);
  const confirm = fieldControl(t.workspace, "I confirmed that this remote load stopped");
  confirm.checked = true; confirm.dispatch("change");
  assert.equal(release.disabled, false);
  release.click(); await settle();
  assert.deepEqual(calls, [{action:"lmstudio.release_interrupted", instance_id:"owned",
    expected_command_key:"load-1", confirmed_remote_stop:true, reason:"Fully restarted LM Studio"}]);
  assert.match(t.workspace.textContent, /confirmation was saved/);
  mount.dispose();
});

test("LM Studio keeps newer readiness when an older status read completes late", async () => {
  const pending = [];
  const t = harness(async (_path, { body }) => {
    if (body.action === "lmstudio.options") return { available: true, config_schema: { properties: {} },
      resource_budget: { total: { vram_bytes_by_device: {} } } };
    if (body.action === "lmstudio.status") return new Promise((resolve) => pending.push(resolve));
    throw new Error("No effects expected");
  });
  const mount = t.renderers.lmstudio();
  await settle();
  byText(t.workspace, "button", "Refresh").click();
  await settle();
  assert.equal(pending.length, 2);
  const row = { instance_id: "owned", request: { model_key: "small", config: { contextLength: 8192 } }, active_requests: 0 };
  pending[1]({ instances: [{ ...row, state: "ready" }] });
  await settle();
  assert.match(t.workspace.textContent, /ready/);
  pending[0]({ instances: [{ ...row, state: "loading", progress: .5 }] });
  await settle();
  assert.match(t.workspace.textContent, /ready/);
  assert.equal(t.workspace.querySelectorAll("progress").length, 0);
  mount.dispose();
});

test("LM Studio clearly reports unavailable management without a load effect", async () => {
  const t = harness(async (_path, { body }) => {
    assert.equal(body.action, "lmstudio.options");
    return { available: false };
  });
  const mount = t.renderers.lmstudio();
  await settle();
  assert.match(t.workspace.textContent, /management is not configured/);
  assert.equal(byText(t.workspace, "button", "Find models").disabled, true);
  mount.dispose();
});

test("LM Studio offload choices send exact SDK values only after confirmation", async () => {
  for (const [choice, percent, expected] of [["off", null, "off"], ["max", null, "max"], ["", null, undefined], ["custom", "37.5", 0.375], ["custom", "0", "off"]]) {
    const options = { available: true, sdk_version: "1.5.0", unsupported_options: {},
      config_schema: { properties: { contextLength: { type: "integer", minimum: 512, maximum: 32768 },
        gpu: { type: "object", properties: { ratio: { anyOf: [{ type: "number" }] } } } } },
      resource_budget: { total: { vram_bytes_by_device: {} } } };
    const loads = [];
    const t = harness(async (_path, { body }) => {
      if (body.action === "lmstudio.options") return options;
      if (body.action === "lmstudio.status") return { instances: [] };
      if (body.action === "lmstudio.inventory") return { downloaded: [{ modelKey: "small", type: "llm", maxContextLength: 4096 }] };
      if (body.action === "lmstudio.load") { loads.push(body); return { instance: { state: "ready" } }; }
      throw new Error("Unexpected action");
    });
    const mount = t.renderers.lmstudio();
    await settle();
    byText(t.workspace, "button", "Find models").click();
    await settle();
    const model = fieldControl(t.workspace, "Downloaded model");
    model.value = "small"; model.dispatch("change");
    await settle();
    const offload = fieldControl(t.workspace, "GPU offload");
    offload.value = choice; offload.dispatch("change");
    if (percent !== null) fieldControl(t.workspace, "GPU layers (%)").value = percent;
    assert.equal(byText(t.workspace, "button", "Load model").disabled, true);
    const consent = fieldControl(t.workspace, "Use these settings and resource reservations");
    consent.checked = true; consent.dispatch("change");
    byText(t.workspace, "button", "Load model").click();
    await settle();
    assert.equal(loads.length, 1);
    assert.equal(loads[0].config.gpu?.ratio, expected);
    assert.equal(loads[0].confirmed, true);
    mount.dispose();
  }
});

test("factory requires explicit application and UI dependencies", () => {
  assert.throws(() => createModelWorkspaceRenderers({}), /panel must be a function/);

  let panelCalls = 0;
  const renderers = createModelWorkspaceRenderers({
    panel() { panelCalls += 1; return null; },
    applicationClient: { invoke: async () => ({}) },
    apiClient: { discover: async () => modelCapabilityCatalog() },
    componentsClient: { firstRun: async () => ({ offers: [] }) },
    navigate() {},
    makeIdentity: (prefix) => `${prefix}-test-id`,
    documentRef: new FakeDocument()
  });
  assert.equal(panelCalls, 0, "factory construction must not resolve DOM cached during shell startup");
  assert.equal(typeof renderers.library, "function");
});

test("mounted model reads abort on suspend and dispose without background retries", async () => {
  const observedSignals = [];
  const testHarness = harness((_path, options) => new Promise((_resolve, reject) => {
    observedSignals.push(options.signal);
    options.signal.addEventListener("abort", () => {
      const error = new Error("aborted");
      error.name = "AbortError";
      reject(error);
    }, { once: true });
  }));

  const mount = testHarness.renderers.library();
  await settle();
  assert.equal(observedSignals.length, 4);
  assert.equal(observedSignals.every((signal) => !signal.aborted), true);

  mount.suspend();
  await settle();
  assert.equal(observedSignals.slice(0, 4).every((signal) => signal.aborted), true);
  assert.equal(testHarness.application.calls.length, 4, "suspend must not start another read");

  mount.resume();
  await settle();
  assert.equal(observedSignals.length, 8, "resume performs one new finite read group");
  assert.equal(observedSignals.slice(4).every((signal) => !signal.aborted), true);

  mount.dispose();
  await settle();
  assert.equal(observedSignals.slice(4).every((signal) => signal.aborted), true);
  assert.equal(testHarness.application.calls.length, 8, "dispose must not retry an aborted read");
  assert.equal(testHarness.errors.length, 0);
});

test("Library performs bounded catalog, preset, Hub activity, and inventory reads", async () => {
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet" && body.action === "presets") return presets();
    if (path === "/models/hub" && body.action === "downloads") return hubDownloads();
    if (path === "/models/hub" && body.action === "inventory") return hubInventory();
    throw new Error(`unexpected ${path}`);
  });
  const mount = testHarness.renderers.library();
  await settle();
  assert.deepEqual(testHarness.application.calls.map((call) => [call.path, call.options.body?.action ?? null]), [
    ["/models/catalog", null],
    ["/models/fleet", "presets"],
    ["/models/hub", "downloads"],
    ["/models/hub", "inventory"]
  ]);
  assert.equal(
    testHarness.application.calls.find((call) => call.path === "/models/fleet")
      .options.readOnly,
    true
  );
  assert.match(testHarness.workspace.textContent, /agent-rocko\.default/);
  assert.match(testHarness.workspace.textContent, /Downloaded files become usable after loading/i);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("HF access loads on disclosure, uses a private draft, and saves only in POST body", async () => {
  let configured = false;
  const stored = [];
  const token = "hf_SyntheticUiTest123";
  const t = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet") return presets();
    if (body.action === "downloads") return hubDownloads();
    if (body.action === "inventory") return hubInventory();
    if (body.action === "credential_status") return { schema_version: 1, configured };
    if (body.action === "credential_save") {
      assert.equal(body.token, token);
      configured = true;
      return { schema_version: 1, configured };
    }
    if (body.action === "credential_clear") {
      configured = false;
      return { schema_version: 1, configured };
    }
    throw new Error("unexpected request");
  }, [], modelCapabilityCatalog(), { getItem() { return null; }, setItem(...args) { stored.push(args); }, removeItem() {} });
  const mount = t.renderers.library();
  await settle();
  assert.equal(t.application.calls.some(c => c.options.body?.action === "credential_status"), false);
  const disclosure = byText(t.workspace, "summary", "Hugging Face access").parentNode;
  disclosure.open = true;
  disclosure.dispatch("toggle");
  await settle();
  assert.match(t.workspace.textContent, /Token status: Not set/);
  const input = fieldControl(t.workspace, "HF token");
  assert.equal(input.type, "password");
  input.value = token;
  input.dispatch("input");
  byText(t.workspace, "button", "Refresh activity").click();
  await settle();
  assert.equal(fieldControl(t.workspace, "HF token").value, token);
  assert.equal(input.value, "", "detached password elements must be cleared");
  assert.equal(JSON.stringify(stored).includes(token), false);
  assert.equal(t.workspace.textContent.includes(token), false);
  byText(t.workspace, "button", "Save token").click();
  await settle();
  assert.match(t.workspace.textContent, /Token status: Saved/);
  assert.equal(fieldControl(t.workspace, "HF token").value, "");
  const save = t.application.calls.find(c => c.options.body?.action === "credential_save");
  assert.equal(save.path, "/models/hub/actions");
  assert.equal(save.options.readOnly, undefined);
  byText(t.workspace, "button", "Remove token").click();
  await settle();
  assert.match(t.workspace.textContent, /Token status: Not set/);
  fieldControl(t.workspace, "HF token").value = token;
  fieldControl(t.workspace, "HF token").dispatch("input");
  mount.suspend();
  assert.equal(fieldControl(t.workspace, "HF token").value, "");
  mount.resume();
  await settle();
  assert.equal(fieldControl(t.workspace, "HF token").value, "");
  assert.deepEqual(t.notices, []);
  mount.dispose();
});

test("HF access rejects malformed status and ignores a save completing after suspension", async () => {
  let statusReads = 0;
  let completeSave;
  let saveSignal;
  const t = harness(async (path, { body, signal }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet") return presets();
    if (body.action === "downloads") return hubDownloads();
    if (body.action === "inventory") return hubInventory();
    if (body.action === "credential_status") {
      statusReads++;
      return statusReads === 1 ? { schema_version: 1, configured: true, token: "unexpected-secret" } : { schema_version: 1, configured: false };
    }
    if (body.action === "credential_save") {
      saveSignal = signal;
      return new Promise(resolve => { completeSave = resolve; });
    }
    throw new Error("unexpected request");
  });
  const mount = t.renderers.library();
  await settle();
  const disclosure = byText(t.workspace, "summary", "Hugging Face access").parentNode;
  disclosure.open = true;
  disclosure.dispatch("toggle");
  await settle();
  assert.match(t.workspace.textContent, /credential request failed/);
  assert.equal(t.workspace.textContent.includes("unexpected-secret"), false);
  byText(t.workspace, "button", "Retry").click();
  await settle();
  const input = fieldControl(t.workspace, "HF token");
  input.value = "hf_SyntheticUi123";
  input.dispatch("input");
  byText(t.workspace, "button", "Save token").click();
  await settle();
  mount.suspend();
  assert.equal(saveSignal.aborted, true);
  completeSave({ schema_version: 1, configured: true });
  await settle();
  mount.resume();
  await settle();
  assert.match(t.workspace.textContent, /Token status: Not set/);
  assert.equal(fieldControl(t.workspace, "HF token").value, "");
  mount.dispose();
});

test("Library accepts the exact degraded catalog state when bounded reads remain available", async () => {
  const testHarness = harness(
    async (path, { body }) => {
      if (path === "/models/catalog") return catalog();
      if (path === "/models/fleet" && body.action === "presets") return presets();
      if (path === "/models/hub" && body.action === "downloads") return hubDownloads();
      if (path === "/models/hub" && body.action === "inventory") return hubInventory();
      throw new Error(`unexpected ${path}`);
    },
    [],
    modelCapabilityCatalog({ availability: "degraded", acceptsRequests: true })
  );
  const mount = testHarness.renderers.library();
  await settle();
  assert.deepEqual(testHarness.application.calls.map((call) => call.path), [
    "/models/catalog",
    "/models/fleet",
    "/models/hub",
    "/models/hub"
  ]);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Library keeps live Hub search, exact review, and confirmed download as separate steps", async () => {
  let activity = hubDownloads();
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet" && body.action === "presets") return presets();
    if (path === "/models/hub" && body.action === "downloads") return activity;
    if (path === "/models/hub" && body.action === "inventory") return hubInventory();
    if (path === "/models/hub" && body.action === "search") return hubSearchResult();
    if (path === "/models/hub" && body.action === "info") return { ...hubRepository(), gated: true };
    if (path === "/models/hub" && body.action === "download_review") return hubPlan();
    if (path === "/models/hub/actions" && body.action === "download") {
      const entry = hubDownloadEntry();
      activity = hubDownloads([entry]);
      return {
        schema_version: 1,
        batch_id: entry.batch_id,
        downloads: [entry],
        queued: 1,
        automatic_load: false,
        automatic_engine_install: false
      };
    }
    throw new Error(`unexpected ${path} ${body?.action}`);
  });
  const mount = testHarness.renderers.library();
  await settle();

  byText(testHarness.workspace, "button", "Search Hugging Face").click();
  await settle();
  assert.match(testHarness.workspace.textContent, /bartowski\/Qwen3\.8-27B-GGUF/);
  assert.match(testHarness.workspace.textContent, /CHECK ACCESS/);
  assert.doesNotMatch(testHarness.workspace.textContent, /PUBLIC/);
  byText(testHarness.workspace, "button", "Browse exact files").click();
  await settle();
  assert.match(testHarness.workspace.textContent, /GatedYes/);
  assert.match(testHarness.workspace.textContent, /Qwen3\.8-27B-Q4_K_M\.gguf/);
  assert.match(testHarness.workspace.textContent, /Dense \(declared\)/);
  assert.deepEqual(testHarness.workspace.querySelector('[data-hub-repository]').lastScrollIntoView, { block: "start" });
  byText(testHarness.workspace, "button", "Review download").click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.path === "/models/hub/actions"), false);

  const confirmation = descendants(testHarness.workspace).find((node) => node.tagName === "INPUT" && node.type === "checkbox" && node.parentNode?.textContent.includes("Download the files in this reviewed plan"));
  assert.ok(confirmation);
  confirmation.checked = true;
  confirmation.dispatch("change");
  byText(testHarness.workspace, "button", "Start reviewed download").click();
  await settle();
  const effect = testHarness.application.calls.find((call) => call.path === "/models/hub/actions");
  assert.deepEqual(effect.options.body, {
    action: "download",
    reviewed_plan_sha256: "3".repeat(64),
    confirmed: true
  });
  assert.equal(effect.options.readOnly, undefined);
  assert.match(testHarness.workspace.textContent, /0 B \/ 16\.6 GiB/);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Library reviews one download, includes references on consent and refreshes after removal", async () => {
  const binding = { kind: "huggingface_file", repository_id: "Test/Model", revision: "a".repeat(40),
    filename: "local.gguf", sha256: "b".repeat(64) };
  const model = { ...binding, binding, size_bytes: 1024, single_copy_shared_cache: true };
  const refs = [{kind: "local setup", name: "Tiny chat"}];
  let removed = false;
  const t = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet" && body.action === "presets") return presets();
    if (body.action === "downloads") return hubDownloads();
    if (body.action === "inventory") return hubInventory(removed ? [] : [model]);
    if (body.action === "remove_review") return {model: {...model, size_bytes: 3072},
      files: [model, {...model, filename: "second-shard.gguf", size_bytes: 2048}], references: refs,
      advisories: ["Endpoint local may use this model: check."], blockers: [], review_sha256: "1".repeat(64)};
    if (path === "/models/hub/actions" && body.action === "remove") {
      assert.deepEqual(body, {action: "remove", binding, review_sha256: "1".repeat(64), also_remove_references: true});
      removed = true;
      return {status: "removed", model_disk_freed_bytes: 1024, references_removed: refs,
        give_back: {words: "Give space back to Windows.", where: "Settings > Storage"}};
    }
    throw new Error("unexpected " + path);
  });
  const mount = t.renderers.library();
  try {
    await settle();
    descendants(t.workspace).find(node => node.tagName === "BUTTON" && node.textContent === "Remove").click();
    await settle();
    assert.match(t.workspace.textContent, /Remove local\.gguf\?/);
    assert.match(t.workspace.textContent, /1\.00 KiB/);
    assert.match(t.workspace.textContent, /Tiny chat/);
    assert.match(t.workspace.textContent, /second-shard.gguf/);
    assert.match(t.workspace.textContent, /3\.00 KiB/);
    assert.match(t.workspace.textContent, /may use this model: check/);
    assert.equal(byText(t.workspace, "button", "Confirm removal").disabled, true);
    assert.equal(removed, false);
    const checkbox = fieldControl(t.workspace, "Also remove the listed references");
    checkbox.checked = true;
    checkbox.dispatch("change");
    byText(t.workspace, "button", "Confirm removal").click();
    await settle();
    assert.equal(removed, true);
    assert.doesNotMatch(t.workspace.textContent, /Downloaded local models \(1/);
    assert.match(t.workspace.textContent, /Give space back to Windows/);
  } finally { mount.dispose(); }
});

test("Library cancel interrupts a silent progress poll instead of dropping the click", async () => {
  const originalSetTimeout = globalThis.setTimeout;
  let scheduledPoll = null;
  let downloadsReads = 0;
  let resolveSilentPoll = null;
  let activity = hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (delay === 2000) {
      scheduledPoll = callback;
      return 4242;
    }
    return originalSetTimeout(callback, delay, ...args);
  };
  try {
    const testHarness = harness(async (path, { body }) => {
      if (path === "/models/catalog") return catalog();
      if (path === "/models/fleet" && body.action === "presets") return presets();
      if (path === "/models/hub" && body.action === "downloads") {
        downloadsReads += 1;
        if (downloadsReads === 1) return activity;
        return new Promise((resolve) => { resolveSilentPoll = resolve; });
      }
      if (path === "/models/hub" && body.action === "inventory") return hubInventory();
      if (path === "/models/hub/actions" && body.action === "cancel") {
        activity = hubDownloads([hubDownloadEntry("cancelled")]);
        return activity.downloads[0];
      }
      throw new Error(`unexpected ${path} ${body?.action}`);
    });
    const mount = testHarness.renderers.library();
    await settle();
    assert.equal(typeof scheduledPoll, "function");

    scheduledPoll();
    await settle();
    assert.equal(typeof resolveSilentPoll, "function");
    byText(testHarness.workspace, "button", "Cancel").click();
    await settle();

    const cancel = testHarness.application.calls.find(
      (call) => call.path === "/models/hub/actions" && call.options.body?.action === "cancel"
    );
    assert.ok(cancel);
    resolveSilentPoll(activity);
    await settle();
    assert.equal(testHarness.errors.length, 0);
    mount.dispose();
  } finally {
    globalThis.setTimeout = originalSetTimeout;
  }
});

test("catalog pages gate unavailable model harnesses without invoking model capabilities", async () => {
  const unavailable = modelCapabilityCatalog({
    availability: "unavailable",
    acceptsRequests: false,
    reason: "The model harness runtime is disabled."
  });
  const testHarness = harness(
    async (path) => {
      throw new Error(`model capability must not be invoked: ${path}`);
    },
    [],
    unavailable
  );

  const library = testHarness.renderers.library();
  await settle();
  assert.equal(testHarness.application.calls.length, 0);
  assert.match(testHarness.workspace.textContent, /Model catalog runtime is unavailable/);
  assert.match(testHarness.workspace.textContent, /model harness runtime is disabled/i);
  library.dispose();

  const playground = testHarness.renderers.playground();
  await settle();
  assert.equal(testHarness.application.calls.length, 0);
  assert.match(testHarness.workspace.textContent, /Direct model catalog is unavailable/);
  assert.match(testHarness.workspace.textContent, /will not invoke the unavailable capability/i);
  assert.equal(testHarness.apiCalls.length, 2);
  assert.equal(
    testHarness.apiCalls.every((call) => call.includeUnavailable === true),
    true
  );
  assert.equal(testHarness.errors.length, 0);
  playground.dispose();
});

test("Load starts on an installed qualified preset and keeps an explicit later choice", async () => {
  const partial = preset({ installation_state: "partial" });
  const stock = preset({
    preset_id: "local.llama-cpp-stock",
    preset_ref: "local.llama-cpp-stock@1.0.0",
    display_name: "Local llama.cpp stock",
    component_ids: ["inference.llama-cpp.stock"]
  });
  const h = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets([partial, stock]);
    if (body.action === "status") return fleetStatus();
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount = h.renderers.load();
  await settle();
  assert.equal(fieldControl(h.workspace, "Engine preset").value, "local.llama-cpp-stock");
  const choice = fieldControl(h.workspace, "Engine preset");
  choice.value = "local.vllm-throughput";
  choice.dispatch("change");
  byText(h.workspace, "button", "Refresh load status").click();
  await settle();
  assert.equal(fieldControl(h.workspace, "Engine preset").value, "local.vllm-throughput");
  assert.deepEqual(h.errors, []);
  mount.dispose();
});

test("Load & Place enforces plan before a confirmed load and preserves the exact reviewed configuration", async () => {
  const testHarness = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets();
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    if (body.action === "load") {
      return {
        schema_version: 1,
        action: "load",
        idempotent: false,
        plan_sha256: body.reviewed_plan_sha256,
        route: route()
      };
    }
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount = testHarness.renderers.load();
  await settle();
  for (const [label, value] of [
    ["Repository ID", "Test/ServiceModel"],
    ["Exact commit revision", "1".repeat(40)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"]
  ]) {
    const control = fieldControl(testHarness.workspace, label);
    control.value = value;
    control.dispatch("input");
  }
  for (const role of ["Team leader", "Coder"]) {
    const label = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent === role);
    assert.ok(label, `missing role ${role}`);
    const control = descendants(label).find((node) => node.tagName === "INPUT");
    control.checked = true;
    control.dispatch("change");
  }
  const servedModel = fieldControl(testHarness.workspace, "Served model ID");
  servedModel.value = "unsafe..model";
  servedModel.dispatch("input");
  byText(testHarness.workspace, "button", "Review load").click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "load_plan"), false);
  assert.match(testHarness.workspace.textContent, /path traversal syntax/i);
  const repairedServedModel = fieldControl(testHarness.workspace, "Served model ID");
  repairedServedModel.value = "model-1";
  repairedServedModel.dispatch("input");
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "load"), false);
  byText(testHarness.workspace, "button", "Review load").click();
  await settle();
  const planCall = testHarness.application.calls.find((call) => call.options.body?.action === "load_plan");
  assert.ok(planCall);
  assert.equal(planCall.options.readOnly, true);
  assert.equal(planCall.options.timeoutMs, 30 * 60 * 1000, "cold local verification has a separate finite deadline");
  assert.match(testHarness.workspace.textContent, /Memory and concurrency planning/);
  assert.match(testHarness.workspace.textContent, /CPU thread setting 2/);
  assert.match(testHarness.workspace.textContent, /File size is not peak RAM or VRAM/);
  assert.deepEqual(planCall.options.body.configuration.supported_roles, ["coder", "orchestrator", "worker"]);
  assert.equal(planCall.options.body.configuration.resource_request.vram_bytes_by_device["GPU-11111111-2222-3333-4444-555555555555"], 6144 * 1024 * 1024);
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "load"), false);

  const consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("I reviewed this exact plan"));
  const consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  const staleLoad = byText(testHarness.workspace, "button", "Load reviewed route");
  byText(testHarness.workspace, "button", "Refresh load status").click();
  staleLoad.click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "load"), false, "refresh invalidates the reviewed plan before effects");

  byText(testHarness.workspace, "button", "Review load").click();
  await settle();
  const renewedConsentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("I reviewed this exact plan"));
  const renewedConsent = descendants(renewedConsentLabel).find((node) => node.tagName === "INPUT");
  renewedConsent.checked = true;
  renewedConsent.dispatch("change");
  byText(testHarness.workspace, "button", "Load reviewed route").click();
  await settle();
  const loadCall = testHarness.application.calls.find((call) => call.options.body?.action === "load");
  assert.ok(loadCall);
  assert.equal(loadCall.options.timeoutMs, 30 * 60 * 1000, "cold native startup retains a finite model-only allowance");
  assert.equal(Object.hasOwn(loadCall.options, "readOnly"), false);
  assert.deepEqual(loadCall.options.body.configuration, planCall.options.body.configuration);
  assert.equal(loadCall.options.body.reviewed_plan_sha256, "6".repeat(64));
  assert.equal(loadCall.options.body.confirmed, true);
  assert.match(testHarness.notices[0], /unified ingress/);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("GPU placement controls preserve device order, bind split weights and invalidate old reviews", async () => {
  const gpu1 = "GPU-11111111-2222-3333-4444-555555555555";
  const gpu2 = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
  const buun = preset({ preset_id: "local.llama-cpp-buun", preset_ref: "local.llama-cpp-buun@1.0.0",
    component_ids: ["inference.llama-cpp.buun"], selection_capabilities: ["inference.llama-cpp"], model_binding: "caller_supplied" });
  const status = fleetStatus();
  status.resources.total_resources.vram_bytes_by_device[gpu2] = 12 * 1024 ** 3;
  const h = harness(async (path, { body }) => {
    if (body.action === "presets") return presets([buun]);
    if (body.action === "status") return status;
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  const set = (label, value, event = "input") => {
    const control = fieldControl(h.workspace, label); control.value = value; control.dispatch(event);
  };
  const toggle = (prefix, enabled) => {
    const label = descendants(h.workspace).find((n) => n.tagName === "LABEL" && n.textContent.startsWith(prefix));
    const control = label.querySelector("input"); control.checked = enabled; control.dispatch("change");
  };
  set("Engine preset", "local.llama-cpp-buun", "change");
  set("GGUF source", "huggingface_file", "change");
  for (const [label,value] of [["Repository ID","Test/GGUF"],["Exact commit revision","1".repeat(40)],
    ["Repository filename","model.gguf"],["Verified file SHA-256","2".repeat(64)]]) set(label,value);
  // Selection order is the CUDA order even when it differs from the displayed list.
  toggle("Use GPU 2", true); set("GPU 2 memory", "6144", "change");
  toggle("Use GPU 1", true);
  const reviewBeforeMemoryBlur=byText(h.workspace,"button","Review load");
  set("GPU 1 memory", "12288", "change");
  assert.equal(byText(h.workspace,"button","Review load"),reviewBeforeMemoryBlur,"valid GPU memory blur must not replace the next click target");
  set("GPU offload","all","change"); set("Cache precision","f16","change");
  byText(h.workspace,"button","Split by reserved memory").click();
  assert.equal(fieldControl(h.workspace,"Tensor split").value,"6144,12288");
  byText(h.workspace,"button","Review load").click(); await settle();
  const call = h.application.calls.find((c) => c.options.body?.action === "load_plan");
  assert.deepEqual(call.options.body.configuration.gpu_uuids,[gpu2,gpu1]);
  assert.deepEqual(call.options.body.configuration.engine_options.tensor_split,[6144,12288]);
  assert.equal(call.options.body.configuration.resource_request.vram_bytes_by_device[gpu1],12288 * 1024 ** 2);
  const consent = descendants(h.workspace).find((n) => n.tagName === "LABEL" && n.textContent.includes("I reviewed this exact plan")).querySelector("input");
  consent.checked = true; consent.dispatch("change");
  const oldLoad = byText(h.workspace,"button","Load reviewed route");
  toggle("Use GPU 2",false);
  oldLoad.click(); await settle();
  assert.equal(fieldControl(h.workspace,"Tensor split").value,"");
  assert.equal(h.application.calls.some((c) => c.options.body?.action === "load"),false);
  // Incomplete memory edits must not silently retain the previous amount.
  set("GPU 1 memory","","change");
  const manual = descendants(h.workspace).find((n) => n.tagName === "DETAILS" && n.textContent.startsWith("Manual GPU reservations (advanced)"));
  assert.equal(manual.open,true,"invalid input exposes an editable recovery path");
  assert.equal(fieldControl(h.workspace,"Stable GPU reservations").attributes["aria-invalid"],"true");
  assert.match(manual.textContent,/positive whole number of MiB/);
  byText(h.workspace,"button","Review load").click(); await settle();
  assert.equal(h.application.calls.filter((c) => c.options.body?.action === "load_plan").length,1);
  assert.match(h.workspace.textContent,/VRAM/i);
  set("Stable GPU reservations",`${gpu1}=8192`);
  const manualReview = byText(h.workspace,"button","Review load");
  fieldControl(h.workspace,"Stable GPU reservations").dispatch("change");
  assert.equal(byText(h.workspace,"button","Review load"),manualReview);
  assert.equal(fieldControl(h.workspace,"GPU 1 memory").disabled,false);
  assert.equal(Number(fieldControl(h.workspace,"GPU 1 memory").value),8192);
  byText(h.workspace,"button","Review load").click(); await settle();
  const corrected = h.application.calls.filter((c) => c.options.body?.action === "load_plan");
  assert.equal(corrected.length,2);
  assert.equal(corrected[1].options.body.configuration.resource_request.vram_bytes_by_device[gpu1],8192 * 1024 ** 2);
  assert.equal(h.application.calls.some((c) => c.options.body?.action === "load"),false);
  assert.equal(h.errors.length,0); mount.dispose();
});

test("Buun load review binds VBR budgets, separate value cache and rejects unsafe placement", async () => {
  const buun = preset({ preset_id: "local.llama-cpp-buun", preset_ref: "local.llama-cpp-buun@1.0.0",
    display_name: "Local Buun llama.cpp", component_ids: ["inference.llama-cpp.buun"],
    selection_capabilities: ["inference.llama-cpp"], model_binding: "caller_supplied" });
  const stock = preset({ ...buun, preset_id: "local.llama-cpp-stock", preset_ref: "local.llama-cpp-stock@1.0.0",
    component_ids: ["inference.llama-cpp.stock"] });
  const h = harness(async (path, { body }) => {
    if (body.action === "presets") return presets([preset(), buun, stock, preset({ ...buun, preset_id: "local.llama-cpp-rotor", preset_ref: "local.llama-cpp-rotor@1.0.0", component_ids: ["inference.llama-cpp.rotor"] })]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount = h.renderers.load();
  await settle();
  function set(label, value, event = "input") {
    const field = descendants(h.workspace).find((node) => node.tagName === "LABEL" && node.textContent.startsWith(label));
    assert.ok(field, label);
    const control = descendants(field).find((node) => ["INPUT", "SELECT", "TEXTAREA"].includes(node.tagName));
    control.value = value; control.dispatch(event);
  }
  set("Engine preset", "local.llama-cpp-buun", "change");
  set("GGUF source", "huggingface_file", "change");
  for (const [label, value] of [["Repository ID", "Test/GGUF"], ["Exact commit revision", "1".repeat(40)],
    ["Repository filename", "model.gguf"], ["Verified file SHA-256", "2".repeat(64)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"]]) set(label, value);
  set("GPU offload", "all", "change");
  set("Cache precision", "vbr", "change");
  set("Value cache", "turbo4", "change");
  assert.match(h.workspace.textContent, /reset and rebuild/);
  set("VBR memory", "6144");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.match(h.workspace.textContent, /leave reserved VRAM/);
  assert.equal(h.application.calls.some((c) => c.options.body?.action === "load_plan"), false);
  set("VBR memory", "1024"); set("VBR quality floor", "4.25");
  set("VBR codec", "turbo", "change"); set("VBR entry tier", "q8_0", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.match(h.workspace.textContent, /Classic VBR entry requires the classic codec/);
  assert.equal(h.application.calls.some(c => c.options.body?.action === "load_plan"), false);
  set("VBR entry tier", "turbo8", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  const call = h.application.calls.find((c) => c.options.body?.action === "load_plan");
  assert.ok(call);
  assert.equal(call.options.body.configuration.engine_options.kv_cache_dtype_v, "turbo4");
  assert.deepEqual(call.options.body.configuration.engine_options.buun_vbr,
    { vram_mib: 1024, floor_bpv: 4.25, reclaim_floor_bpv: 8.125, reset_keep_fraction: 0.25, codec: "turbo", entry: "turbo8" });
  set("Engine preset", "local.llama-cpp-rotor", "change");
  assert.match(h.workspace.textContent, /Rotor.*experimental and model-dependent/);
  set("Cache precision", "planar3", "change"); set("Value cache", "iso4", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  const rotorCall = h.application.calls.filter(c => c.options.body?.action === "load_plan").at(-1);
  assert.equal(rotorCall.options.body.configuration.runtime_build, "rotor");
  assert.equal(rotorCall.options.body.configuration.engine_options.kv_cache_dtype, "planar3");
  assert.equal(rotorCall.options.body.configuration.engine_options.kv_cache_dtype_v, "iso4");
  assert.equal(Object.hasOwn(rotorCall.options.body.configuration.engine_options, "buun_vbr"), false);
  set("Engine preset", "local.llama-cpp-stock", "change");
  assert.equal(fieldControl(h.workspace, "Cache precision").value, "");
  assert.doesNotMatch(h.workspace.textContent, /VBR memory \(MiB\)/);
  assert.equal(h.errors.length, 0); mount.dispose();
});

test("Typed llama load controls bind the exact review and retain stable main GPU identity", async () => {
  const gpuA = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", gpuB = "GPU-11111111-2222-3333-4444-555555555555";
  const buun = preset({ preset_id: "local.llama-cpp-buun", preset_ref: "local.llama-cpp-buun@1.0.0",
    component_ids: ["inference.llama-cpp.buun"], selection_capabilities: ["inference.llama-cpp"], model_binding: "caller_supplied" });
  const h = harness(async (path, { body }) => {
    if (body.action === "presets") return presets([buun]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  const set = (label, value, event = "input") => {
    const shell = descendants(h.workspace).find(node => node.tagName === "LABEL" && node.textContent.startsWith(label));
    assert.ok(shell, `missing field ${label}`);
    const control = descendants(shell).find(node => ["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName));
    control.value = value; control.dispatch(event);
  };
  const toggle = (name, checked) => {
    const label = descendants(h.workspace).find(node => node.tagName === "LABEL" && node.textContent.startsWith(name));
    const control = label.querySelector("input"); control.checked = checked; control.dispatch("change");
  };
  set("Engine preset", "local.llama-cpp-buun", "change");
  set("GGUF source", "huggingface_file", "change");
  for (const [name, value] of [["Repository ID", "Test/GGUF"], ["Exact commit revision", "1".repeat(40)],
    ["Repository filename", "model.gguf"], ["Verified file SHA-256", "2".repeat(64)],
    ["Stable GPU reservations", `${gpuB}=8192\n${gpuA}=12288`]]) set(name, value);
  set("GPU offload", "all", "change");
  set("GPU split mode", "row", "change");
  set("Main GPU", gpuA, "change");
  set("Tensor split", "1,2");
  set("Batch size", "512", "change"); set("Physical batch size", "128");
  set("Flash Attention", "off", "change");
  toggle("Memory map model", false); toggle("Lock model pages in RAM", true);
  byText(h.workspace, "button", "Review load").click(); await settle();
  const plans = () => h.application.calls.filter(call => call.options.body?.action === "load_plan");
  assert.equal(plans().length, 1, h.workspace.textContent);
  const config = plans()[0].options.body.configuration;
  assert.deepEqual(config.gpu_uuids, [gpuB, gpuA]);
  assert.equal(config.engine_options.main_gpu_uuid, gpuA);
  for (const [key, value] of Object.entries({ split_mode: "row", ubatch_size: 128, flash_attention: "off", mmap: false, mlock: true })) {
    assert.equal(config.engine_options[key], value);
  }
  set("Cache precision", "q8_0", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1);
  assert.match(h.workspace.textContent, /Quantized KV cache requires Flash Attention/);
  set("Flash Attention", "auto", "change");
  set("Physical batch size", "1024");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1);
  assert.match(h.workspace.textContent, /Physical batch size.*512/);
  assert.equal(h.application.calls.some(call => call.options.body?.action === "load"), false);
  assert.equal(h.errors.length, 0); mount.dispose();
});

test("Load & Place carries TQ-proven llama CPU thread and batch controls into the exact review", async () => {
  const llamaPreset = preset({
    preset_id: "local.llama-cpp-stock",
    preset_ref: "local.llama-cpp-stock@1.0.0",
    display_name: "Local llama.cpp stock",
    component_ids: ["inference.llama-cpp.stock"],
    selection_capabilities: ["inference.llama-cpp"],
    model_binding: "caller_supplied"
  });
  const cudaPreset = {...llamaPreset, preset_id:"local.llama-cpp-stock-cuda", preset_ref:"local.llama-cpp-stock-cuda@1.0.0", component_ids:["inference.llama-cpp.stock-cuda"]};
  const testHarness = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets([preset(), llamaPreset, cudaPreset]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount = testHarness.renderers.load();
  await settle();

  const initialGpuReservations = fieldControl(testHarness.workspace, "Stable GPU reservations");
  initialGpuReservations.value = "GPU-11111111-2222-3333-4444-555555555555=6144";
  initialGpuReservations.dispatch("input");
  const engine = fieldControl(testHarness.workspace, "Engine preset");
  engine.value = "local.llama-cpp-stock";
  engine.dispatch("change");
  assert.equal(fieldControl(testHarness.workspace, "Batch size").value, "256");
  for (const [id,expected] of [["local.llama-cpp-stock-cuda","2048"],["local.llama-cpp-stock","256"]]) {
    const selector=fieldControl(testHarness.workspace,"Engine preset");selector.value=id;selector.dispatch("change");
    assert.equal(fieldControl(testHarness.workspace,"Batch size").value,expected);
  }
  assert.equal(fieldControl(testHarness.workspace, "Stable GPU reservations").value, "");
  assert.equal(fieldControl(testHarness.workspace, "Stable GPU reservations").disabled, true);
  assert.equal(fieldControl(testHarness.workspace, "GPU layers").value, "0");
  assert.equal(fieldControl(testHarness.workspace, "Shared context tokens").value, "32768");
  assert.match(testHarness.workspace.textContent, /16,384 tokens with 4 slots gives each request 4,096/);
  assert.equal(fieldControl(testHarness.workspace, "GPU layers").disabled, true);
  assert.equal(fieldControl(testHarness.workspace, "Tensor split").disabled, true);
  const source = fieldControl(testHarness.workspace, "GGUF source");
  const disclosure = key => descendants(testHarness.workspace).find(node => node.dataset?.loadDisclosure === key);
  for (const key of ["identity", "resources"]) {
    disclosure(key).open = true;
    disclosure(key).dispatch("toggle");
  }
  source.value = "huggingface_file";
  source.dispatch("change");
  assert.equal(disclosure("identity").open, true, "load identities stay open through a selector redraw");
  assert.equal(disclosure("resources").open, true, "load resource settings stay open through a selector redraw");
  for (const [label, value] of [
    ["Repository ID", "bartowski/Qwen3.8-27B-GGUF"],
    ["Exact commit revision", "1".repeat(40)],
    ["Repository filename", "Qwen3.8-27B-Q4_K_M.gguf"],
    ["Verified file SHA-256", "2".repeat(64)],
    ["Threads", "2"]
  ]) {
    const control = fieldControl(testHarness.workspace, label);
    control.value = value;
    control.dispatch("input");
  }
  const batch = fieldControl(testHarness.workspace, "Batch size");
  batch.value = "512";
  batch.dispatch("change");
  for (const id of ["local.llama-cpp-stock-cuda","local.llama-cpp-stock"]) {
    const selector=fieldControl(testHarness.workspace,"Engine preset");selector.value=id;selector.dispatch("change");
    assert.equal(fieldControl(testHarness.workspace,"Batch size").value,"512","keep the user's explicit batch size when switching presets");
  }
  byText(testHarness.workspace, "button", "Review load").click();
  await settle();

  const call = testHarness.application.calls.find((item) => item.options.body?.action === "load_plan");
  assert.ok(call);
  assert.deepEqual(call.options.body.configuration.engine_options, {
    kv_cache_dtype: null,
    threads: 2,
    batch_size: 512,
    tool_template: false,
    reasoning: "auto",
    reasoning_budget: null,
    gpu_layers: 0,
    tensor_split: []
  });
  assert.deepEqual(call.options.body.configuration.gpu_uuids, []);
  assert.deepEqual(call.options.body.configuration.resource_request.vram_bytes_by_device, {});
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

for (const rejected of [false, true]) test(`Load requires authoritative refresh after ${rejected ? "a capacity refusal" : "an unproven receipt"}`, async () => {
  let statusReads = 0;
  const testHarness = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets();
    if (body.action === "status") { statusReads += 1; return fleetStatus(); }
    if (body.action === "load_plan") return loadPlan(body.configuration);
    if (body.action === "load") {
      if (rejected) throw Object.assign(new Error("Model resource admission rejected: cpu_millicores requested=4000 available=3560"), {status:409, code:"models.fleet.route_unavailable"});
      return {
        schema_version: 1,
        action: "load",
        idempotent: false,
        plan_sha256: body.reviewed_plan_sha256,
        route: route({
          state: "stopped",
          published: false,
          available_capacity: 0,
          worker_state: null,
          contained_process_count: 0,
          active_health: null
        })
      };
    }
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount = testHarness.renderers.load();
  await settle();
  for (const [label, value] of [
    ["Repository ID", "Test/ServiceModel"],
    ["Exact commit revision", "1".repeat(40)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"]
  ]) {
    const control = fieldControl(testHarness.workspace, label);
    control.value = value;
    control.dispatch("input");
  }
  byText(testHarness.workspace, "button", "Review load").click();
  await settle();
  let consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("I reviewed this exact plan"));
  let consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  byText(testHarness.workspace, "button", "Load reviewed route").click();
  await settle();

  assert.match(testHarness.workspace.textContent, /result is unknown|outcome is unknown/i);
  if (rejected) assert.match(testHarness.workspace.textContent, /cpu_millicores requested=4000 available=3560/, "show the actual refusal while retaining the reconciliation gate");
  assert.equal(testHarness.notices.length, 0, "an invalid terminal receipt must not claim a successful load");
  consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("I reviewed this exact plan"));
  consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  assert.equal(byText(testHarness.workspace, "button", "Load reviewed route").disabled, true);
  assert.equal(testHarness.application.calls.filter((call) => call.options.body?.action === "load").length, 1);

  byText(testHarness.workspace, "button", "Refresh load status").click();
  await settle();
  assert.equal(statusReads, 2);
  assert.doesNotMatch(testHarness.workspace.textContent, /result is unknown|outcome is unknown/i);
  mount.dispose();
});

test("Playground requires local review and sends one non-streaming non-agent inference request", async () => {
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/inference") {
      return {
        session_id: body.session_id,
        request_id: body.request_id,
        status: "completed",
        replayed: false,
        result: {
          request_id: body.request_id,
          provider_id: "test.provider",
          requested_model: "worker-model",
          observed_model: "worker-model",
          content: "READY",
          finish_reason: "stop",
          usage: { prompt_tokens: 4, completion_tokens: 1, total_tokens: 5 },
          latency_ms: 12.5,
          response_sha256: "7".repeat(64)
        }
      };
    }
    throw new Error(`unexpected ${path}`);
  });
  const mount = testHarness.renderers.playground();
  await settle();
  const prompt = fieldControl(testHarness.workspace, "Prompt");
  prompt.value = "Return READY.";
  prompt.dispatch("input");
  assert.equal(testHarness.application.calls.some((call) => call.path === "/models/inference"), false);
  byText(testHarness.workspace, "button", "Review request").click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.path === "/models/inference"), false);
  const consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
  const consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  const staleRun = byText(testHarness.workspace, "button", "Send to model");
  byText(testHarness.workspace, "button", "Refresh models").click();
  staleRun.click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.path === "/models/inference"), false, "catalog refresh invalidates the reviewed inference before effects");

  byText(testHarness.workspace, "button", "Review request").click();
  const renewedConsentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
  const renewedConsent = descendants(renewedConsentLabel).find((node) => node.tagName === "INPUT");
  renewedConsent.checked = true;
  renewedConsent.dispatch("change");
  byText(testHarness.workspace, "button", "Send to model").click();
  await settle();
  const inference = testHarness.application.calls.find((call) => call.path === "/models/inference");
  assert.ok(inference);
  assert.equal(inference.options.body.stream, false);
  assert.equal(Object.hasOwn(inference.options.body, "route_ref"), false);
  assert.deepEqual(inference.options.body.messages, [{ role: "user", content: "Return READY." }]);
  assert.match(testHarness.workspace.textContent, /READY/);
  assert.match(testHarness.workspace.textContent, /separate from Chat/);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Playground retains explicit API and LM Studio route identity in its reviewed request", async () => {
  for (const route of ["endpoint:mini", "model-route:lmstudio/ar-lms-test"]) {
    const testHarness = harness(async (path) => {
      assert.equal(path, "/models/catalog");
      return catalog([{ id: route, object: "model", created: 0, owned_by: "agent-rocko",
        route_kind: "configured", route_ref: route, served_model: "test-model", display_name:"Friendly model", reasoning_effort:"high" }]);
    });
    const mount = testHarness.renderers.playground();
    await settle();
    const choice=fieldControl(testHarness.workspace,"Model");
    assert.equal(choice.children[0].textContent,"Friendly model · High reasoning");
    assert.equal(byText(testHarness.workspace, "summary", "Local sampling"), null);
    const prompt = fieldControl(testHarness.workspace, "Prompt");
    prompt.value = "Return READY."; prompt.dispatch("input");
    byText(testHarness.workspace, "button", "Review request").click();
    await settle();
    assert.ok(testHarness.workspace.textContent.includes(route));
    assert.equal(testHarness.errors.length, 0);
    assert.equal(testHarness.application.calls.some((call) => call.path === "/models/inference"), false);
    mount.dispose();
  }
});

test("Playground reviews and sends explicit local sampling only on Rocko-owned routes", async () => {
  const route = "local.fleet-one";
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog([{
      id: route, object: "model", created: 0, owned_by: "agent-rocko",
      route_kind: "configured", route_ref: route, served_model: "fleet-model",
      provider_id: "agent-rocko-local"
    }]);
    if (path === "/models/inference") return {
      session_id: body.session_id, request_id: body.request_id,
      status: "completed", replayed: false,
      result: { request_id: body.request_id, provider_id: "agent-rocko-local",
        requested_model: "fleet-model", observed_model: "fleet-model",
        content: "READY", finish_reason: "stop", usage: null,
        latency_ms: 1, response_sha256: "7".repeat(64) }
    };
    throw new Error(`unexpected ${path}`);
  });
  const mount = testHarness.renderers.playground();
  await settle();
  assert.ok(byText(testHarness.workspace, "summary", "Local sampling"));
  for (const [label, value] of [["Prompt", "Return READY."], ["Top-P", "0.9"],
    ["Top-K", "40"], ["Min-P", "0.05"]]) {
    const control = fieldControl(testHarness.workspace, label);
    control.value = value;
    control.dispatch("input");
  }
  byText(testHarness.workspace, "button", "Review request").click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.path === "/models/inference"), false);
  assert.match(testHarness.workspace.textContent, /"top_p": 0\.9/);
  assert.match(testHarness.workspace.textContent, /"top_k": 40/);
  assert.match(testHarness.workspace.textContent, /"min_p": 0\.05/);
  const consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
  const consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  byText(testHarness.workspace, "button", "Send to model").click();
  await settle();
  const sent = testHarness.application.calls.find((call) => call.path === "/models/inference");
  assert.ok(sent);
  assert.deepEqual({ top_p: sent.options.body.top_p, top_k: sent.options.body.top_k,
    min_p: sent.options.body.min_p }, { top_p: 0.9, top_k: 40, min_p: 0.05 });
  assert.equal(sent.options.body.route_ref, route);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Playground recovery reuses the exact uncertain request identity without automatic retry", async () => {
  let invocationCount = 0;
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/inference") {
      invocationCount += 1;
      if (invocationCount === 1) throw new Error("connection ended before a terminal response");
      return {
        session_id: body.session_id,
        request_id: body.request_id,
        status: "completed",
        replayed: true,
        result: {
          request_id: body.request_id,
          provider_id: "test.provider",
          requested_model: "worker-model",
          observed_model: "worker-model",
          content: "RECOVERED",
          finish_reason: "stop",
          usage: null,
          latency_ms: 1,
          response_sha256: "8".repeat(64)
        }
      };
    }
    throw new Error(`unexpected ${path}`);
  });
  const mount = testHarness.renderers.playground();
  await settle();
  const prompt = fieldControl(testHarness.workspace, "Prompt");
  prompt.value = "Return RECOVERED.";
  prompt.dispatch("input");
  byText(testHarness.workspace, "button", "Review request").click();
  let consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
  let consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  byText(testHarness.workspace, "button", "Send to model").click();
  await settle();

  assert.equal(invocationCount, 1);
  assert.match(testHarness.workspace.textContent, /result is unknown|outcome is unknown/i);
  assert.ok(byText(testHarness.workspace, "button", "Retry previous request"));
  assert.equal(fieldControl(testHarness.workspace, "Prompt").disabled, true);
  consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
  consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  byText(testHarness.workspace, "button", "Retry previous request").click();
  await settle();

  const attempts = testHarness.application.calls.filter((call) => call.path === "/models/inference");
  assert.equal(attempts.length, 2);
  assert.ok(attempts.every((call) => !Object.hasOwn(call.options, "readOnly")));
  assert.equal(attempts[0].options.body.request_id, attempts[1].options.body.request_id);
  assert.match(testHarness.workspace.textContent, /RECOVERED/);
  assert.equal(testHarness.notices.length, 1);
  mount.dispose();
});

test("Loaded lifecycle reads status before release and never force-releases active work", async () => {
  const liveRoute = route();
  const testHarness = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "routes") return {
      schema_version: 1,
      routes: [liveRoute],
      configured_routes: [{ route_ref: liveRoute.route_ref }],
      private_endpoints_exposed: false
    };
    if (body.action === "route_status") return liveRoute;
    if (body.action === "route_release") return {
      schema_version: 1,
      action: "release",
      idempotent: false,
      route: route({ state: "stopped", published: false, available_capacity: 0, worker_state: null, contained_process_count: 0, active_health: null, released_at_ns: 3 })
    };
    throw new Error(`unexpected ${body.action}`);
  });
  const mount = testHarness.renderers.loaded();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "route_release"), false);
  byText(testHarness.workspace, "button", "Review release readiness").click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "route_status"), true);
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "route_release"), false);
  const consentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Release this model connection"));
  const consent = descendants(consentLabel).find((node) => node.tagName === "INPUT");
  consent.checked = true;
  consent.dispatch("change");
  assert.equal(consent.isConnected, true, "release consent must retain its semantic browser reference");
  const staleRelease = byText(testHarness.workspace, "button", "Release route");
  byText(testHarness.workspace, "button", "Refresh loaded routes").click();
  staleRelease.click();
  await settle();
  assert.equal(testHarness.application.calls.some((call) => call.options.body?.action === "route_release"), false, "inventory refresh invalidates release review before effects");
  assert.ok(byText(testHarness.workspace, "button", "Refresh loaded routes"), "refresh must return to a ready terminal state");

  byText(testHarness.workspace, "button", "Review release readiness").click();
  await settle();
  const renewedConsentLabel = descendants(testHarness.workspace).find((node) => node.tagName === "LABEL" && node.textContent.includes("Release this model connection"));
  const renewedConsent = descendants(renewedConsentLabel).find((node) => node.tagName === "INPUT");
  renewedConsent.checked = true;
  renewedConsent.dispatch("change");
  byText(testHarness.workspace, "button", "Release route").click();
  await settle();
  const release = testHarness.application.calls.find((call) => call.options.body?.action === "route_release");
  assert.ok(release);
  assert.equal(Object.hasOwn(release.options, "readOnly"), false);
  for (const action of ["routes", "route_status"]) {
    assert.equal(
      testHarness.application.calls.find((call) => call.options.body?.action === action)
        .options.readOnly,
      true
    );
  }
  assert.equal(release.options.body.instance_id, "model-1");
  assert.equal(release.options.body.confirmed, true);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Loaded explains lost resource ownership and retains explicit release", async () => {
  const expired = route({ state: "cleanup_incomplete", published: false,
    available_capacity: 0, active_health: false,
    failure_code: "model.resource_lease_unavailable" });
  const testHarness = harness(async () => ({ schema_version: 1, routes: [expired],
    configured_routes: [], private_endpoints_exposed: false }));
  const mount = testHarness.renderers.loaded();
  await settle();
  assert.match(testHarness.workspace.textContent, /resource reservation expired or could not be verified/);
  assert.match(testHarness.workspace.textContent, /cannot accept work/);
  assert.ok(byText(testHarness.workspace, "button", "Review release readiness"));
  assert.equal(testHarness.application.calls.some(call => call.options.body?.action === "route_release"), false);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Loaded shows an LM Studio model without implying an empty pool or offering distro release", async () => {
  const testHarness = harness(async (path, { body }) => {
    assert.equal(path, "/models/fleet");
    assert.equal(body.action, "routes");
    return { schema_version: 1, routes: [], configured_routes: [], private_endpoints_exposed: false,
      lmstudio_routes: [{ route_ref: "model-route:lmstudio/ar-lms-test", display_name: "Qwen local",
        state: "ready", published: true, capacity: 4, active_invocation_count: 2,
        available_capacity: 2, context_tokens: 16384 }] };
  });
  const mount = testHarness.renderers.loaded();
  await settle();
  assert.match(testHarness.workspace.textContent, /Qwen local/);
  assert.match(testHarness.workspace.textContent, /16384/);
  assert.match(testHarness.workspace.textContent, /2 \/ 4/);
  assert.doesNotMatch(testHarness.workspace.textContent, /No local models loaded|No owned local model routes/);
  assert.equal(byText(testHarness.workspace, "button", "Review release readiness"), null);
  byText(testHarness.workspace, "button", "Manage in LM Studio").click();
  assert.deepEqual(testHarness.navigation.at(-1), ["models", "lmstudio"]);
  assert.equal(testHarness.application.calls.length, 1);
  mount.dispose();
});

test("Capacity and Engines remain finite read-only projections on mount", async () => {
  const offer = {
    id: "inference.vllm",
    display_name: "vLLM",
    kind: "inference-engine",
    description: "Optional local vLLM runtime.",
    installed_status: "installed",
    starts_automatically: false,
    expensive: true,
    install_method: "python_package",
    target: { qualification_status: "qualified", version: "1.0", ref: "lock" },
    compatibility: { environment: "shared_python" },
    capabilities: ["inference.vllm"]
  };
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/fleet" && body.action === "status") return fleetStatus();
    if (path === "/models/fleet" && body.action === "team_catalog") return teamCatalog();
    if (path === "/models/fleet" && body.action === "presets") return presets([preset({
      qualification_state: "catalog_changed",
      qualification_blockers: ["component:inference.vllm:installed_target_changed"]
    })]);
    throw new Error(`unexpected ${path}`);
  }, [offer]);

  const capacity = testHarness.renderers.capacity();
  await settle();
  assert.match(testHarness.workspace.textContent, /Resources reserved by Agent Rocko/);
  assert.match(testHarness.workspace.textContent, /GPU-11111111-2222-3333-4444-555555555555/);
  capacity.dispose();

  const engines = testHarness.renderers.engines();
  await settle();
  assert.match(testHarness.workspace.textContent, /Inference Engines & Optional Runtimes/);
  assert.match(testHarness.workspace.textContent, /vLLM/);
  assert.match(testHarness.workspace.textContent, /Catalog qualification/);
  assert.match(testHarness.workspace.textContent, /installed runtime or its dependencies differ/);
  assert.match(testHarness.workspace.textContent, /does not establish load readiness/);
  assert.equal(testHarness.application.calls.some((call) => ["load", "route_release"].includes(call.options.body?.action)), false);
  assert.ok(
    testHarness.application.calls
      .filter((call) => ["status", "presets"].includes(call.options.body?.action))
      .every((call) => call.options.readOnly === true)
  );
  assert.equal(testHarness.errors.length, 0);
  engines.dispose();
});

test("Capacity shows the first 100 routes and the full inventory count", async () => {
  const aggregate = fleetStatus();
  aggregate.configured_model_routes = Array.from({ length: 137 }, (_unused, index) => ({
    route_ref: `model-route-${String(index).padStart(2, "0")}`,
    model: `model-${index}`,
    route_status_kind: "not_observed",
    request_readiness_state: "configured_unverified",
    health_state: "not_observed",
    capacity: 1,
    active_invocation_count: null,
    available_capacity: null,
    queued_invocation_count: null,
    queueing_enabled: null,
    occupancy_ratio_millionths: null,
    endpoint_included: false
  }));
  aggregate.configured_model_route_count = aggregate.configured_model_routes.length;
  aggregate.model_route_status_count = aggregate.configured_model_route_count;
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/fleet" && body.action === "status") return aggregate;
    if (path === "/models/fleet" && body.action === "team_catalog") return teamCatalog();
    throw new Error(`unexpected ${path}`);
  });

  const mount = testHarness.renderers.capacity();
  await settle();
  assert.match(testHarness.workspace.textContent, /Showing 100 of 137 configured models/);
  assert.match(testHarness.workspace.textContent, /model-route-99/);
  assert.doesNotMatch(testHarness.workspace.textContent, /model-route-100/);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});

test("Capacity reviews, applies, reads, and releases an existing-route inference team", async () => {
  const aggregate = fleetStatus();
  aggregate.configured_model_routes = [{
    route_ref: "local.test",
    model: "models/test.gguf",
    route_status_kind: "managed_local",
    request_readiness_state: "request_ready",
    health_state: "ready",
    capacity: 1,
    active_invocation_count: 0,
    available_capacity: 1,
    queued_invocation_count: 0,
    queueing_enabled: false,
    occupancy_ratio_millionths: 0,
    endpoint_included: false
  }];
  aggregate.configured_model_route_count = 1;
  const catalogRoute = {
    route_ref: "local.test",
    provider_id: "local",
    model: "models/test.gguf",
    privacy: "local",
    transport: "local_model_worker",
    supported_roles: ["worker"],
    capacity: 1
  };
  const storageValues = new Map();
  const storage = {
    getItem(key) { return storageValues.get(key) ?? null; },
    setItem(key, value) { storageValues.set(key, value); },
    removeItem(key) { storageValues.delete(key); }
  };
  const testHarness = harness(async (path, { body }) => {
    assert.equal(path, "/models/fleet");
    if (body.action === "status") return aggregate;
    if (body.action === "team_catalog") return teamCatalog([catalogRoute]);
    if (body.action === "team_plan") return teamPlan();
    if (body.action === "team_apply") return teamAdoption();
    if (body.action === "team_status") return teamAdoption();
    if (body.action === "team_release") return teamAdoption("released");
    throw new Error(`unexpected ${body.action}`);
  }, [], modelCapabilityCatalog(), storage);

  const mount = testHarness.renderers.capacity();
  await settle();
  byText(testHarness.workspace, "button", "Review team adoption").click();
  await settle();
  assert.match(testHarness.workspace.textContent, /TEAM REVIEW/i);

  let confirm = testHarness.workspace.querySelector("[data-model-team-apply-confirm]");
  confirm.checked = true;
  confirm.dispatch("change");
  byText(testHarness.workspace, "button", "Apply reviewed team").click();
  await settle();
  assert.match(testHarness.workspace.textContent, /SAVED MODEL TEAM/i);
  assert.equal(
    storageValues.get("agent-rocko.models.last-inference-team-adoption-id"),
    "inference-team-test"
  );

  byText(testHarness.workspace, "button", "Refresh team status").click();
  await settle();
  confirm = testHarness.workspace.querySelector("[data-model-team-release-confirm]");
  confirm.checked = true;
  confirm.dispatch("change");
  byText(testHarness.workspace, "button", "Release adopted team").click();
  await settle();
  assert.match(testHarness.workspace.textContent, /Released/);
  assert.equal(storageValues.size, 0);

  const calls = Object.fromEntries(testHarness.application.calls
    .filter((call) => call.options.body?.action?.startsWith("team_"))
    .map((call) => [call.options.body?.action, call.options]));
  assert.equal(calls.team_catalog.readOnly, true);
  assert.equal(calls.team_plan.readOnly, true);
  assert.equal(calls.team_status.readOnly, true);
  assert.equal(Object.hasOwn(calls.team_apply, "readOnly"), false);
  assert.equal(Object.hasOwn(calls.team_release, "readOnly"), false);
  assert.equal(calls.team_apply.body.confirmed, true);
  assert.equal(calls.team_release.body.confirmed, true);
  assert.equal(testHarness.errors.length, 0);
  mount.dispose();
});


test("vLLM media limits preserve zero, validate before planning and omit blank defaults", async () => {
  const h = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets();
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected ${body.action}`);
  });
  const mount = h.renderers.load();
  await settle();
  const set = (label, value) => {
    const control = fieldControl(h.workspace, label);
    control.value = value; control.dispatch("input");
  };
  const plans = () => h.application.calls.filter(call => call.options.body?.action === "load_plan");
  for (const [label, value] of [
    ["Repository ID", "Test/ServiceModel"], ["Exact commit revision", "1".repeat(40)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"],
    ["Images per prompt", "2"], ["Audio inputs per prompt", "0"],
    ["Media processor options", '{"max_pixels":200704}']
  ]) set(label, value);
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1);
  assert.deepEqual(plans()[0].options.body.configuration.engine_options.limit_mm_per_prompt, {image:2, audio:0});
  assert.deepEqual(plans()[0].options.body.configuration.engine_options.mm_processor_kwargs, {max_pixels:200704});
  set("Media processor options", '{"trust_remote_code":true}');
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1);
  assert.match(h.workspace.textContent, /cannot override model acquisition/);
  set("Media processor options", ""); set("Images per prompt", "65");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1);
  set("Images per prompt", ""); set("Audio inputs per prompt", "");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 2);
  assert.equal(Object.hasOwn(plans()[1].options.body.configuration.engine_options, "limit_mm_per_prompt"), false);
  assert.equal(Object.hasOwn(plans()[1].options.body.configuration.engine_options, "mm_processor_kwargs"), false);
  assert.deepEqual(h.errors, []);
  mount.dispose();
});


test("llama projector review binds exact artifact and rejects a crossed projector receipt", async () => {
  let crossProjector = false;
  const h = harness(async (path,{body}) => {
    if (body.action === "presets") return presets([preset({preset_id:"local.llama-cpp-stock",preset_ref:"local.llama-cpp-stock@1.0.0",component_ids:["inference.llama-cpp.stock"]})]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") {
      const result = loadPlan(body.configuration);
      if (body.configuration.projector_binding) result.model.projector = {
        binding:crossProjector ? {kind:"product_artifact",artifact_id:"sha256:"+"c".repeat(64)} : body.configuration.projector_binding,
        content_identity_sha256:"b".repeat(64),size_bytes:128,
      };
      return result;
    }
    throw new Error(`unexpected ${path}`);
  });
  let mount = h.renderers.load(); await settle();
  const set = (label,value,event="input") => {const field=fieldControl(h.workspace,label);field.value=value;field.dispatch(event);};
  set("GGUF artifact identity","sha256:"+"a".repeat(64));
  set("Projector source","product_artifact","change");
  set("Projector artifact identity","sha256:"+"b".repeat(64));
  byText(h.workspace,"button","Review load").click(); await settle();
  assert.match(h.workspace.textContent,/Projector size/);
  assert.deepEqual(h.application.calls.find(c=>c.options.body?.action==="load_plan").options.body.configuration.projector_binding,
    {kind:"product_artifact",artifact_id:"sha256:"+"b".repeat(64)});
  mount.dispose(); mount=h.renderers.load(); await settle();
  assert.equal(fieldControl(h.workspace,"Projector artifact identity").value,"sha256:"+"b".repeat(64));
  assert.equal(fieldControl(h.workspace,"GGUF artifact identity").value,"sha256:"+"a".repeat(64));
  crossProjector=true;
  byText(h.workspace,"button","Review load").click(); await settle();
  assert.match(h.workspace.textContent,/crossed the requested projector/);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});


test("saved setups restore exact media and GPU settings, invalidate review and never load implicitly", async () => {
  let saved=null;
  const h=harness(async(path,{body})=>{
    if(body.action==="presets")return presets();
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_plan")return loadPlan(body.configuration);
    if(body.action==="load_preset_save"){
      saved={name:body.name,configuration:structuredClone(body.configuration),configuration_sha256:"a".repeat(64)};
      return {schema_version:1,name:body.name,configuration_sha256:saved.configuration_sha256,saved:true,starts_models:false};
    }
    if(body.action==="load_presets")return {schema_version:1,presets:saved?[structuredClone(saved)]:[],starts_models:false,max_presets:64};
    if(body.action==="load_preset_delete"){assert.equal(body.expected_sha256,saved.configuration_sha256);saved=null;return{schema_version:1,name:body.name,deleted:true,starts_models:false};}
    throw new Error(`Unexpected ${path}: ${body.action}`);
  });
  let mount=h.renderers.load();await settle();
  const set=(label,value)=>{const control=fieldControl(h.workspace,label);control.value=value;control.dispatch("input");};
  for(const [label,value]of[["Repository ID","Test/Vision"],["Exact commit revision","1".repeat(40)],["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144"],["Images per prompt","3"],["Audio inputs per prompt","0"],["Media processor options",'{"max_pixels":200704}'],["Setup name","Vision - two slots"],["Requests at once","2"],["Reasoning parser","qwen3"]])set(label,value);
  const enableDraft=fieldControl(h.workspace,"Enable experimental DFlash");enableDraft.checked=true;enableDraft.dispatch("change");
  for(const [label,value]of[["Draft repository ID","Test/Draft"],["Selected commit","8".repeat(40)],["DFlash tokens","6"]])set(label,value);
  const pin=fieldControl(h.workspace,"Allow WSL pinned memory");pin.checked=true;pin.dispatch("change");
  byText(h.workspace,"button","Save current setup").click();await settle();
  const expected=structuredClone(saved.configuration);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load_plan"),false);
  assert.equal(h.application.calls.find(c=>c.options.body?.action==="load_presets").options.readOnly,true);
  mount.dispose();mount=h.renderers.load();await settle();
  byText(h.workspace,"button","Show saved setups").click();await settle();
  const choice=fieldControl(h.workspace,"Saved setup");choice.value="Vision - two slots";choice.dispatch("change");
  set("Images per prompt","1");
  byText(h.workspace,"button","Apply setup").click();await settle();
  assert.equal(fieldControl(h.workspace,"Images per prompt").value,"3");
  assert.equal(fieldControl(h.workspace,"Audio inputs per prompt").value,"0");
  assert.equal(fieldControl(h.workspace,"Reasoning parser").value,"qwen3");
  assert.equal(fieldControl(h.workspace,"Draft repository ID").value,"Test/Draft");
  assert.equal(fieldControl(h.workspace,"DFlash tokens").value,"6");
  assert.equal(fieldControl(h.workspace,"Allow WSL pinned memory").checked,true);
  byText(h.workspace,"button","Review load").click();await settle();
  assert.deepEqual(h.application.calls.find(c=>c.options.body?.action==="load_plan").options.body.configuration,expected);
  byText(h.workspace,"button","Apply setup").click();await settle();
  assert.equal(descendants(h.workspace).some(n=>n.dataset?.modelLoadConfirm),false);
  byText(h.workspace,"button","Delete saved setup").click();await settle();
  assert.equal(saved,null);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});


test("Hub trending can browse without a query; model cards are text and file pages stay bounded", async()=>{
  const repository=hubRepository();repository.files=Array.from({length:121},(_,i)=>({...repository.files[0],filename:`model-${i}.gguf`}));
  repository.files[120].filename="mmproj-F16.gguf";repository.file_count=121;
  const h=harness(async(path,{body})=>{
    if(path==="/models/catalog")return catalog();
    if(body.action==="presets")return presets();
    if(body.action==="downloads")return hubDownloads();
    if(body.action==="inventory")return hubInventory();
    if(body.action==="search"){assert.equal(body.query,"");assert.equal(body.sort,"trendingScore");return{...hubSearchResult(),query:"",sort:"trendingScore"};}
    if(body.action==="info")return repository;
    if(body.action==="model_card")return{schema_version:1,repository_id:repository.repository_id,revision:repository.revision,found:true,truncated:false,content:"# Model card\n<script>not executable</script>",format:"markdown_text"};
    throw new Error(`unexpected ${path}:${body.action}`);
  });
  const mount=h.renderers.library();await settle();
  const query=descendants(h.workspace).find(node=>node.dataset?.focusKey==="models.library.hub.query");query.value="";query.dispatch("input");
  const sort=fieldControl(h.workspace,"Sort");sort.value="trendingScore";sort.dispatch("change");
  byText(h.workspace,"button","Search Hugging Face").click();await settle();
  byText(h.workspace,"button","Browse exact files").click();await settle();
  const reviewCount=()=>descendants(h.workspace).filter(n=>n.tagName==="BUTTON"&&n.textContent==="Review download").length;
  assert.equal(reviewCount(),50);
  byText(h.workspace,"button","Next files").click();await settle();
  assert.match(h.workspace.textContent,/Files 51-100 of 121/);
  byText(h.workspace,"button","Read model card").click();await settle();
  assert.equal(descendants(h.workspace).filter(n=>n.tagName==="PRE").some(n=>n.textContent.includes("<script>not executable</script>")),true);
  assert.equal(descendants(h.workspace).some(n=>n.tagName==="SCRIPT"),false);
  const filter=fieldControl(h.workspace,"File name");filter.value="mmproj";filter.dispatch("input");
  byText(h.workspace,"button","Filter files").click();await settle();
  assert.equal(reviewCount(),1);assert.match(h.workspace.textContent,/Files 1-1 of 1/);
  assert.deepEqual(h.errors,[]);mount.dispose();
});

test("direct URL review requires fresh approval and downloaded artifacts hand off to the load form", async (t) => {
  const artifact = {kind:"product_artifact",artifact_id:"sha256:"+"a".repeat(64)};
  let started=false;
  const entry={...hubDownloadEntry("complete"),source_kind:"direct_url",source_origin:"https://models.example",repository_id:null,revision:null,
    filename:"model.gguf",expected_size:null,bytes_downloaded:6,sha256:"a".repeat(64),binding:artifact};
  const h=harness(async(path,options)=>{
    const body=options.body;
    if(path==="/models/catalog")return catalog();
    if(body.action==="presets")return presets([preset({preset_id:"local.llama-cpp-stock",preset_ref:"local.llama-cpp-stock@1.0.0",component_ids:["inference.llama-cpp.stock"]})]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="downloads")return hubDownloads(started?[entry]:[]);
    if(body.action==="inventory")return hubInventory();
    if(body.action==="url_review"){
      assert.equal(options.method,"POST");assert.equal(options.readOnly,true);
      return {schema_version:1,plan_kind:"direct_url",repository_id:null,revision:null,source_origin:"https://models.example",source_sha256:"d".repeat(64),
        files:[{filename:body.filename,sha256:body.sha256,size_bytes:null,kind:"gguf"}],file_count:1,known_total_bytes:0,unknown_size_count:1,
        maximum_bytes:body.maximum_bytes,maximum_disk_bytes:body.maximum_bytes*2,timeout_seconds:body.timeout_seconds,
        single_copy_shared_cache:true,automatic_load:false,automatic_engine_install:false,plan_sha256:"b".repeat(64)};
    }
    if(body.action==="download"){started=true;return{schema_version:1,batch_id:entry.batch_id,downloads:[entry],queued:1,automatic_load:false,automatic_engine_install:false};}
    throw Error(`Unexpected ${path}:${body.action}`);
  });
  let mount=h.renderers.library();await settle();
  const set=(key,value)=>{const c=descendants(h.workspace).find(n=>n.dataset?.focusKey===`models.library.${key}`);c.value=value;c.dispatch("input");};
  t.after(() => mount.dispose());
  set("directUrl","http://models.example/model");set("directFilename","model.gguf");
  byText(h.workspace,"button","Review link").click();await settle();
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="url_review"),false);
  set("directUrl","https://models.example/model?signature=secret");
  byText(h.workspace,"button","Review link").click();await settle();
  assert.equal(byText(h.workspace,"button","Start reviewed download").disabled,true);
  const consent=fieldControl(h.workspace,"Download the files in this reviewed plan");consent.checked=true;consent.dispatch("change");
  set("directMaxMiB","8192");
  assert.equal(byText(h.workspace,"button","Start reviewed download"),null);
  assert.equal(started,false);
  byText(h.workspace,"button","Review link").click();await settle();
  const secondConsent=fieldControl(h.workspace,"Download the files in this reviewed plan");secondConsent.checked=true;secondConsent.dispatch("change");
  byText(h.workspace,"button","Start reviewed download").click();await settle();
  assert.equal(started,true);
  assert.equal(descendants(h.workspace).find(n=>n.dataset?.focusKey==="models.library.directUrl").value,"");
  byText(h.workspace,"button","Use in Load local").click();
  assert.deepEqual(h.navigation.at(-1),["models","load"]);
  mount.dispose();mount=h.renderers.load();await settle();
  assert.equal(fieldControl(h.workspace,"GGUF artifact identity").value,artifact.artifact_id);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  assert.deepEqual(h.errors,[]);mount.dispose();
});


test("Comfy requirement handoff prefills all-format search without a network search or download", async () => {
  let pending = "workflow-model";
  const t = harness(async (path, {body}) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet" && body.action === "presets") return presets();
    if (path === "/models/hub" && body.action === "downloads") return hubDownloads();
    if (path === "/models/hub" && body.action === "inventory") return hubInventory();
    throw new Error(`unexpected effect ${path}`);
  }, [], modelCapabilityCatalog(), null, () => { const value = pending; pending = null; return value; });
  const mount = t.renderers.library();
  await settle();
  assert.equal(descendants(t.workspace).find(node => node.dataset?.focusKey === "models.library.hub.query").value, "workflow-model");
  assert.equal(fieldControl(t.workspace, "Model format").value, "all");
  assert.equal(pending, null);
  assert.deepEqual(t.errors, []);
  assert.equal(t.application.calls.length, 4);
  mount.dispose();
});


test("Template source review preserves the declared revision and requires separate download confirmation", async () => {
  const plan = hubPlan();
  let requested = {repository_id:plan.repository_id, revision:"release/v1", filename:plan.files[0].filename};
  const t = harness(async (path, {body}) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/fleet" && body.action === "presets") return presets();
    if (path === "/models/hub" && body.action === "downloads") return hubDownloads();
    if (path === "/models/hub" && body.action === "inventory") return hubInventory();
    if (path === "/models/hub" && body.action === "download_review") return plan;
    throw new Error(`unexpected effect ${path}`);
  }, [], modelCapabilityCatalog(), null, null, () => { const source=requested; requested=null; return source; });
  const mount = t.renderers.library();
  await settle();
  assert.match(t.workspace.textContent, /release\/v1/);
  assert.equal(t.application.calls.length, 4);
  byText(t.workspace, "button", "Review required file").click();
  await settle();
  assert.deepEqual(t.application.calls.at(-1).options.body, {
    action:"download_review",repository_id:plan.repository_id,filenames:[plan.files[0].filename],snapshot:false,revision:"release/v1"
  });
  assert.equal(byText(t.workspace,"button","Start reviewed download").disabled,true);
  assert.equal(t.application.calls.some(call=>call.path.endsWith('/actions')),false);
  assert.deepEqual(t.errors,[]);
  mount.dispose();
});

test('Catalog URL handoff fills the existing review form without starting a request or download', async () => {
  let source = {url:'https://example.com/weights.safetensors',filename:'weights.safetensors'};
  const t = harness(async (path, {body}) => {
    if (path === '/models/catalog') return catalog();
    if (path === '/models/fleet' && body.action === 'presets') return presets();
    if (path === '/models/hub' && body.action === 'downloads') return hubDownloads();
    if (path === '/models/hub' && body.action === 'inventory') return hubInventory();
    if (path === '/models/hub' && body.action === 'url_review') throw new Error('Controlled review: no remote download');
    throw new Error(`unexpected effect ${path}`);
  }, [], modelCapabilityCatalog(), null, null, null, () => {const result = source; source = null; return result;});
  const mount = t.renderers.library(); await settle();
  assert.equal(fieldControl(t.workspace,'Download URL').value,'https://example.com/weights.safetensors');
  assert.equal(fieldControl(t.workspace,'Save as').value,'weights.safetensors');
  assert.equal(source,null); assert.equal(t.application.calls.length,4);
  byText(t.workspace,'button','Review link').click(); await settle();
  assert.equal(t.application.calls.at(-1).options.body?.action,'url_review');
  assert.equal(t.application.calls.at(-1).options.body.filename,'weights.safetensors');
  assert.equal(t.application.calls.some(call => call.path.endsWith('/actions')),false);
  mount.dispose();
});


test("Connections shows advertised CLI models without guessing context or changing running choices", async () => {
  const value = harnessSettingsStatus();
  value.cli_model_catalogs = {codex_cli: {status: "available", detail: "CLI-advertised; account access is not verified.",
    models: [{model: "new-cli-model", display_name: "New CLI model", reasoning_efforts: ["low", "medium"],
      default_reasoning_effort: "medium", input_modalities: ["text"]}]}};
  const writes = [];
  const t = harness(async (_path, {body}) => {
    if (body.action === "endpoints.status") return value;
    writes.push(structuredClone(body));
    return {schema_version: 1, saved: value.harness.saved};
  });
  const mount = t.renderers.connections(); await settle();
  const coding = keyInput(t.workspace, "Coding CLI"); coding.value = "codex_cli"; coding.dispatch("change");
  keyInput(t.workspace, "Coding context tokens", "16384");
  const reasoning = keyInput(t.workspace, "Coding reasoning"); reasoning.value = "high"; reasoning.dispatch("change");
  const model = keyInput(t.workspace, "Coding available model");
  assert.match(model.textContent, /new-cli-model/);
  model.value = "new-cli-model"; model.dispatch("change");
  assert.equal(keyInput(t.workspace, "Coding model").value, "new-cli-model");
  assert.equal(keyInput(t.workspace, "Coding context tokens").value, "16384");
  assert.equal(keyInput(t.workspace, "Coding reasoning").value, "high");
  assert.match(t.workspace.textContent, /account access is not verified/);
  assert.match(t.workspace.textContent, /Advertised reasoning: low, medium/);
  assert.match(t.workspace.textContent, /Context is not supplied/);
  assert.equal(writes.length, 0);
  keyInput(t.workspace, "Coding model", "manual-new-id");
  assert.doesNotMatch(t.workspace.textContent, /Advertised reasoning: low, medium/);
  assert.match(t.workspace.textContent, /No advertised metadata for this model/);
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(writes[0].settings.cli.worker.model, "manual-new-id");
  assert.equal(writes[0].settings.cli.worker.context_tokens, 16384);
  mount.dispose();
});


test("Connections explains unsupported discovery and preserves a manual Grok route", async () => {
  const value = harnessSettingsStatus();
  value.cli_model_catalogs = {grok_cli: {status: "unsupported", models: [],
    detail: "AR does not currently support advertised model discovery for Grok CLI. Enter an exact model ID manually."}};
  const writes = [];
  const t = harness(async (_path, {body}) => {
    if (body.action === "endpoints.status") return value;
    writes.push(structuredClone(body));
    return {schema_version: 1, saved: value.harness.saved};
  });
  const mount = t.renderers.connections(); await settle();
  try {
    const coding = keyInput(t.workspace, "Coding CLI");
    coding.value = "grok_cli"; coding.dispatch("change");
    assert.match(t.workspace.textContent, /does not currently support advertised model discovery for Grok CLI/);
    assert.equal(byText(t.workspace, "label", "Coding available model"), null);
    keyInput(t.workspace, "Coding model", "manual-model-id");
    keyInput(t.workspace, "Coding context tokens", "16384");
    const reasoning = keyInput(t.workspace, "Coding reasoning");
    reasoning.value = "high"; reasoning.dispatch("change");
    assert.equal(writes.length, 0);
    byText(t.workspace, "button", "Save harness settings").click(); await settle();
    assert.equal(writes.length, 1);
    assert.equal(writes[0].settings.cli.worker.transport, "grok_cli");
    assert.equal(writes[0].settings.cli.worker.model, "manual-model-id");
    assert.equal(writes[0].settings.cli.worker.context_tokens, 16384);
    assert.equal(writes[0].settings.cli.worker.reasoning_effort, "high");
    assert.deepEqual(t.errors, []);
  } finally { mount.dispose(); }
});


test("Connections saves Claude coding and review with supported controls and manual model IDs", async () => {
  const value = harnessSettingsStatus();
  const writes = [];
  const t = harness(async (_path, {body}) => {
    if (body.action === "endpoints.status") return value;
    writes.push(structuredClone(body));
    return {schema_version: 1, saved: value.harness.saved};
  });
  const mount = t.renderers.connections(); await settle();
  try {
    for (const label of ["Coding", "Review"]) {
      const picker = keyInput(t.workspace, `${label} CLI`);
      assert.ok(picker.children.some(option => option.value === "claude_agent_sdk" && option.textContent === "Claude Code (SDK)"));
      picker.value = "claude_agent_sdk"; picker.dispatch("change");
      const reasoning = keyInput(t.workspace, `${label} reasoning`);
      assert.deepEqual(reasoning.children.map(option => option.value), ["", "low", "medium", "high", "xhigh", "max"]);
      assert.equal(reasoning.children[0].textContent, "Default (Medium)");
      assert.equal(descendants(t.workspace).some(node => node.attributes["aria-label"] === `${label} CLI turns`), false);
      assert.equal(descendants(t.workspace).some(node => node.attributes["aria-label"] === `${label} service tier`), false);
      keyInput(t.workspace, `${label} model`, "claude-manual-model");
    }
    const reasoning = keyInput(t.workspace, "Coding reasoning");
    reasoning.value = "max"; reasoning.dispatch("change");
    assert.equal(writes.length, 0);
    byText(t.workspace, "button", "Save harness settings").click(); await settle();
    assert.equal(writes.length, 1);
    for (const role of ["worker", "reviewer"]) {
      assert.equal(writes[0].settings.cli[role].transport, "claude_agent_sdk");
      assert.equal(writes[0].settings.cli[role].model, "claude-manual-model");
      assert.equal(Object.hasOwn(writes[0].settings.cli[role], "max_turns"), false);
      assert.equal(Object.hasOwn(writes[0].settings.cli[role], "service_tier"), false);
    }
    assert.equal(writes[0].settings.cli.worker.reasoning_effort, "max");
    assert.equal(writes[0].settings.cli.reviewer.reasoning_effort, "");
    assert.deepEqual(t.errors, []);
  } finally { mount.dispose(); }
});


test("Connections announces unavailable reads instead of success even with a draft", async () => {
  const unavailable = { schema_version: 1, available: false };
  let value = unavailable;
  const t = harness(async (_path, { body, readOnly }) => {
    assert.deepEqual(body, { action: "endpoints.status" });
    assert.equal(readOnly, true);
    return value;
  });
  const mount = t.renderers.connections(); await settle();
  const feedback = () => descendants(t.workspace).find(node => node.attributes.role === "status").textContent;
  try {
    assert.equal(feedback(), "Saved connection settings are unavailable in this session.");
    assert.doesNotMatch(t.workspace.textContent, /Connections loaded/);
    assert.equal(byText(t.workspace, "button", "Save connection").disabled, true);
    value = endpointSettings();
    byText(t.workspace, "button", "Refresh").click(); await settle();
    assert.equal(feedback(), "Connections loaded. No model was contacted.");
    fillEndpoint(t.workspace);
    value = unavailable;
    byText(t.workspace, "button", "Refresh").click(); await settle();
    assert.equal(feedback(), "Saved connection settings are unavailable in this session.");
    assert.doesNotMatch(feedback(), /Connections loaded|Settings refreshed/);
    assert.equal(fieldControl(t.workspace, "Connection ID").value, "endpoint:helper");
    assert.equal(byText(t.workspace, "button", "Save connection").disabled, true);
    // Three status reads, plus the one read of the Windows start options at mount.
    assert.deepEqual(t.application.calls.map(call => call.options.body.action).sort(),
      ["endpoints.guardian_options", "endpoints.status", "endpoints.status", "endpoints.status"]);
    assert.deepEqual(t.errors, []);
  } finally { mount.dispose(); }
});

test("Connections previews the shared timeout ceiling without changing saved CLI limits", async () => {
  const settings = {schema_version: 1, provider_limits: {}, background_slots: null,
    model_timeout_seconds: null, cli: {
      worker: {transport: "codex_cli", model: "configured-default", reasoning_effort: "medium", context_tokens: 32768, capacity: 1, timeout_seconds: 360},
      reviewer: {transport: "grok_cli", model: "configured-default", reasoning_effort: "high", context_tokens: 32768, capacity: 1, timeout_seconds: 240}}};
  const value = harnessSettingsStatus(4, settings);
  value.harness.overridden = ["model_timeout_seconds"];
  const before = structuredClone(settings), writes = [];
  const t = harness(async (_path, {body}) => {
    if (body.action === "endpoints.status") return value;
    writes.push(structuredClone(body));
    return {schema_version: 1, saved: {...value.harness.saved, revision: 5}};
  });
  const mount = t.renderers.connections(); await settle();
  try {
    assert.match(t.workspace.textContent, /Blank uses the launch default: 120 seconds unless overridden/);
    assert.match(t.workspace.textContent, /Settings preview with launch defaults: Coding calls use up to 120 seconds/);
    assert.match(t.workspace.textContent, /Settings preview with launch defaults: Review calls use up to 120 seconds/);
    assert.match(t.workspace.textContent, /Launch overrides can change this/);
    const coding = keyInput(t.workspace, "Coding timeout (seconds)");
    const global = keyInput(t.workspace, "Model call timeout (seconds)");
    keyInput(t.workspace, "Model call timeout (seconds)", "360");
    assert.equal(keyInput(t.workspace, "Model call timeout (seconds)"), global);
    assert.equal(keyInput(t.workspace, "Coding timeout (seconds)"), coding);
    assert.match(t.workspace.textContent, /Coding calls use up to 360 seconds/);
    assert.match(t.workspace.textContent, /Review calls use up to 240 seconds/);
    keyInput(t.workspace, "Coding timeout (seconds)", "90");
    assert.match(t.workspace.textContent, /Coding calls use up to 90 seconds/);
    keyInput(t.workspace, "Coding timeout (seconds)", "");
    assert.match(t.workspace.textContent, /Coding calls use up to 360 seconds/);
    keyInput(t.workspace, "Model call timeout (seconds)", "0");
    assert.match(t.workspace.textContent, /Enter timeout limits from 1 to 3600 seconds/);
    keyInput(t.workspace, "Model call timeout (seconds)", "");
    assert.match(t.workspace.textContent, /Coding calls use up to 120 seconds/);
    assert.deepEqual(settings, before);
    assert.equal(writes.length, 0);
  } finally { mount.dispose(); }
});


test("vLLM native cache formats remain explicit in the reviewed load plan", async () => {
  const h = harness(async (path, { body }) => {
    if (body.action === "presets") return presets();
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return {...loadPlan(body.configuration), qualification_warnings:
      body.configuration.engine_options.kv_cache_dtype.startsWith("turboquant") ? ["Experimental TurboQuant quality is not qualified."] : []};
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  for (const [label, value] of [["Repository ID", "Test/ServiceModel"],
    ["Exact commit revision", "1".repeat(40)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"]]) {
    const control = fieldControl(h.workspace, label); control.value=value; control.dispatch("input");
  }
  for (const dtype of ["turboquant_4bit_nc", "float16"]) {
    const cache = fieldControl(h.workspace, "Cache precision"); cache.value=dtype; cache.dispatch("change");
    assert.equal(fieldControl(h.workspace, "Cache precision").value, dtype);
    byText(h.workspace, "button", "Review load").click(); await settle();
    const call = h.application.calls.filter((c)=>c.options.body?.action==="load_plan").at(-1);
    assert.equal(call.options.body.configuration.engine_options.kv_cache_dtype, dtype);
    if (dtype.startsWith("turboquant")) assert.match(h.workspace.textContent, /Experimental TurboQuant quality/);
    assert.equal(call.options.body.configuration.engine_options.prefix_caching, true);
  }
  assert.match(h.workspace.textContent, /Cache compression does not quantize model weights/);
  assert.deepEqual(h.errors, []); mount.dispose();
});


test("Library resumes download progress after a repository browse crosses the poll tick", async () => {
  const originalSetTimeout = globalThis.setTimeout;
  let scheduledPoll = null;
  let resolveRepository = null;
  let repositorySignal = null;
  let reads = 0;
  let activity = hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (delay === 2000) {
      scheduledPoll = callback;
      return 4242;
    }
    return originalSetTimeout(callback, delay, ...args);
  };
  let mount;
  try {
    const testHarness = harness(async (path, { body, signal, timeoutMs }) => {
      if (path === "/models/catalog") return catalog();
      if (path === "/models/fleet" && body.action === "presets") return presets();
      if (path === "/models/hub" && body.action === "downloads") { reads += 1; return activity; }
      if (path === "/models/hub" && body.action === "inventory") return hubInventory();
      if (path === "/models/hub" && body.action === "search") return hubSearchResult();
      if (path === "/models/hub" && body.action === "info") {
        repositorySignal = signal;
        return new Promise(resolve => { resolveRepository = resolve; });
      }
      throw new Error(`unexpected ${path} ${body?.action}`);
    });
    mount = testHarness.renderers.library();
    await settle();
    byText(testHarness.workspace, "button", "Search Hugging Face").click();
    await settle();
    byText(testHarness.workspace, "button", "Browse exact files").click();
    await settle();
    assert.equal(typeof resolveRepository, "function");
    const tick = scheduledPoll; scheduledPoll = null;
    tick();
    await settle();
    assert.equal(repositorySignal.aborted, false, "progress must not abort the user's browse");
    resolveRepository(hubRepository());
    await settle();
    assert.equal(typeof scheduledPoll, "function", "a busy browse must not permanently stop progress");
    const searchBeforePoll = byText(testHarness.workspace, "button", "Search Hugging Face");
    const reviewBeforePoll = byText(testHarness.workspace, "button", "Review full snapshot (1 files)");
    assert.ok(reviewBeforePoll);
    const queryBeforePoll = fieldControl(testHarness.workspace, "Search");
    queryBeforePoll.value = "unfinished search";
    queryBeforePoll.dispatch("input");
    activity = hubDownloads([hubDownloadEntry("complete")]);
    const resumed = scheduledPoll; scheduledPoll = null;
    resumed();
    await settle();
    assert.equal(reads, 2);
    assert.equal(byText(testHarness.workspace, "button", "Search Hugging Face"), searchBeforePoll,
      "background progress must keep browse controls and their semantic references alive");
    assert.equal(byText(testHarness.workspace, "button", "Review full snapshot (1 files)"), reviewBeforePoll);
    assert.equal(fieldControl(testHarness.workspace, "Search"), queryBeforePoll);
    assert.equal(queryBeforePoll.value, "unfinished search");
    assert.match(testHarness.workspace.textContent, /COMPLETE/);
    assert.match(testHarness.workspace.textContent, /Qwen3\.8-27B-Q4_K_M\.gguf/);
    assert.equal(scheduledPoll, null, "completion must stop polling");
    assert.equal(testHarness.errors.length, 0);
    const browse = testHarness.application.calls.find(call => call.options.body?.action === "info");
    assert.ok(browse.options.timeoutMs > 20000 && browse.options.timeoutMs <= 30000,
      "the UI must allow the existing twenty-second upstream read to finish");
    const status = testHarness.application.calls.filter(call => call.options.body?.action === "downloads");
    assert.ok(status.every(call => call.options.timeoutMs === 10000), "local status stays short");
  } finally {
    mount?.dispose();
    globalThis.setTimeout = originalSetTimeout;
  }
});


test("Library successful activity poll clears only its stale-progress error", async () => {
  const originalSetTimeout = globalThis.setTimeout;
  let poll = null;
  let failActivity = false;
  let activity = hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (delay === 2000) { poll = callback; return 4242; }
    return originalSetTimeout(callback, delay, ...args);
  };
  let mount;
  try {
    const h = harness(async (path, { body }) => {
      if (path === "/models/catalog") return catalog();
      if (path === "/models/fleet") return presets();
      if (body.action === "downloads") {
        if (failActivity) throw new Error("The request timed out. Try again.");
        return activity;
      }
      if (body.action === "inventory") return hubInventory();
      if (body.action === "search") throw new Error("Search permission denied");
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    mount = h.renderers.library(); await settle();
    byText(h.workspace, "button", "Search Hugging Face").click(); await settle();
    assert.match(h.workspace.textContent, /Search permission denied/);
    failActivity = true; poll(); await settle();
    assert.match(h.workspace.textContent, /showing last known progress/i);
    assert.match(h.workspace.textContent, /Search permission denied/);
    failActivity = false;
    activity = hubDownloads([hubDownloadEntry("complete")]);
    poll(); await settle();
    assert.match(h.workspace.textContent, /COMPLETE/);
    assert.match(h.workspace.textContent, /Search permission denied/);
    assert.doesNotMatch(h.workspace.textContent, /timed out|last known progress/i);
  } finally { mount?.dispose(); globalThis.setTimeout = originalSetTimeout; }
});


test("vLLM reasoning parser is optional, validated and part of the exact reviewed setup", async () => {
  const h=harness(async(path,{body})=>{
    if(body.action==="presets")return presets();
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_plan")return loadPlan(body.configuration);
    throw new Error(`Unexpected ${path}: ${body.action}`);
  });
  const mount=h.renderers.load();await settle();
  const set=(label,value)=>{const c=fieldControl(h.workspace,label);c.value=value;c.dispatch("input");};
  for(const [label,value]of[["Repository ID","Test/Reasoning"],["Exact commit revision","1".repeat(40)],["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144"]])set(label,value);
  const plans=()=>h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(Object.hasOwn(plans()[0].options.body.configuration.engine_options,"reasoning_parser"),false);
  set("Reasoning parser","qwen3 --trust-remote-code");
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(plans().length,1);
  assert.match(h.workspace.textContent,/reasoning parser is invalid/);
  set("Reasoning parser","qwen3");
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(plans().length,2);
  assert.equal(plans()[1].options.body.configuration.engine_options.reasoning_parser,"qwen3");
  assert.equal(plans()[1].options.body.configuration.engine_options.trust_remote_code,false);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});


test("Library coalesces inventory changes and keeps a slower idle freshness path", async () => {
  const original = globalThis.setTimeout;
  const originalNow = Date.now;
  let now = 100000, next = null, inventories = 0, downloads = 0;
  let activity = hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout = (fn, ms, ...args) => {
    if ([2000, 60000].includes(ms)) { next = {fn, ms}; return 4242; }
    return original(fn, ms, ...args);
  };
  Date.now = () => now;
  let mount;
  try {
    const h = harness(async (path, {body}) => {
      if (path === "/models/catalog") return catalog();
      if (path === "/models/fleet") return presets();
      if (body.action === "downloads") { downloads++; return activity; }
      if (body.action === "inventory") { inventories++; return hubInventory(); }
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    mount = h.renderers.library(); await settle();
    assert.equal(inventories, 1);
    for (let i=0; i<4; i++) { now+=2000; next.fn(); await settle(); }
    assert.equal(downloads, 5);
    assert.equal(inventories, 1, "byte-progress reads must not rescan inventory");
    activity = hubDownloads([hubDownloadEntry("complete"), {...hubDownloadEntry("complete"),download_id:"second"}]);
    next.fn(); await settle();
    assert.equal(inventories, 2, "two completions coalesce into one inventory read");
    assert.equal(next.ms, 60000, "idle inventory stays recoverable and externally fresh");
    now+=60000; next.fn(); await settle();
    assert.equal(inventories, 3);
    byText(h.workspace, "button", "Refresh activity").click(); await settle();
    assert.equal(inventories, 4);
    // A new active job does not make the same old terminal entries new again.
    activity = hubDownloads([...activity.downloads,{...hubDownloadEntry("downloading"),download_id:"third"}]);
    byText(h.workspace, "button", "Refresh activity").click(); await settle();
    const prior=inventories; next.fn(); await settle();
    assert.equal(inventories, prior);
    now+=60000; next.fn(); await settle();
    assert.equal(inventories, prior+1, "slow freshness also applies during a long download");
  } finally { mount?.dispose(); globalThis.setTimeout=original; Date.now=originalNow; }
});

test("Library inventory failures stay independent of activity and recover after completion", async () => {
  const original=globalThis.setTimeout;
  let next, failInventory=false, activity=hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout=(fn,ms,...args)=>{
    if([2000,60000].includes(ms)){next={fn,ms};return 4242;}
    return original(fn,ms,...args);
  };
  let mount;
  try {
    const h=harness(async(path,{body})=>{
      if(path==="/models/catalog")return catalog();
      if(path==="/models/fleet")return presets();
      if(body.action==="downloads")return activity;
      if(body.action==="inventory"){
        if(failInventory)throw new Error("Inventory unavailable");
        return hubInventory();
      }
      if(body.action==="search")throw new Error("Search permission denied");
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    mount=h.renderers.library();await settle();
    byText(h.workspace,"button","Search Hugging Face").click();await settle();
    failInventory=true;activity=hubDownloads([hubDownloadEntry("complete")]);
    next.fn();await settle();
    assert.match(h.workspace.textContent,/COMPLETE/);
    assert.match(h.workspace.textContent,/inventory could not be refreshed; showing last known files/);
    assert.doesNotMatch(h.workspace.textContent,/Download activity could not be refreshed/);
    assert.match(h.workspace.textContent,/Search permission denied/);
    assert.equal(next.ms,60000);
    // A downloads-only successful tick must not erase the inventory warning.
    activity=hubDownloads([hubDownloadEntry("complete"),{...hubDownloadEntry("downloading"),download_id:"new"}]);
    next.fn();await settle();
    next.fn();await settle();
    assert.match(h.workspace.textContent,/last known files/);
    failInventory=false;activity=hubDownloads([hubDownloadEntry("complete")]);
    byText(h.workspace,"button","Refresh activity").click();await settle();
    assert.doesNotMatch(h.workspace.textContent,/last known files|Inventory unavailable/);
    assert.match(h.workspace.textContent,/Search permission denied/);
  } finally {mount?.dispose();globalThis.setTimeout=original;}
});

test("Library ignores an inventory response from a suspended owner", async () => {
  const original=globalThis.setTimeout;
  let tick,resolveInventory,inventoryReads=0,activity=hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout=(fn,ms,...args)=>{
    if([2000,60000].includes(ms)){tick=fn;return 4242;}
    return original(fn,ms,...args);
  };
  let mount;
  try {
    const h=harness(async(path,{body})=>{
      if(path==="/models/catalog")return catalog();
      if(path==="/models/fleet")return presets();
      if(body.action==="downloads")return activity;
      if(body.action==="inventory"){
        if(++inventoryReads===2)return new Promise((resolve)=>{resolveInventory=resolve;});
        return hubInventory();
      }
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    mount=h.renderers.library();await settle();
    activity=hubDownloads([hubDownloadEntry("complete")]);tick();await settle();
    assert.equal(typeof resolveInventory,"function");
    mount.suspend();const text=h.workspace.textContent;
    resolveInventory(hubInventory());await settle();
    assert.equal(h.workspace.textContent,text);
    mount.resume();await settle();
    assert.equal(inventoryReads,3);
    assert.deepEqual(h.errors,[]);
  } finally {mount?.dispose();globalThis.setTimeout=original;}
});


for (const lateFailure of [false, true]) {
  test(`Library activity supersedes a full refresh without a loading latch (${lateFailure})`, async () => {
    let reads = 0, finishCatalog, failCatalog;
    let activity = hubDownloads([hubDownloadEntry("downloading")]);
    const h = harness(async (path, {body}) => {
      if (path === "/models/catalog") {
        if (++reads === 2) return new Promise((resolve, reject) => {finishCatalog=resolve; failCatalog=reject;});
        return catalog();
      }
      if (path === "/models/fleet") return presets();
      if (body.action === "downloads") return structuredClone(activity);
      if (body.action === "inventory") return hubInventory();
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    const mount = h.renderers.library();
    try {
      await settle();
      byText(h.workspace, "button", "Refresh").click(); await settle();
      assert.equal(typeof finishCatalog, "function");
      assert.ok(byText(h.workspace, "button", "Reading...")?.disabled);
      activity = hubDownloads([hubDownloadEntry("complete")]);
      byText(h.workspace, "button", "Refresh activity").click(); await settle();
      assert.equal(Boolean(byText(h.workspace, "button", "Reading...")), false);
      assert.equal(byText(h.workspace, "button", "Refresh").disabled, false);
      assert.match(h.workspace.textContent, /COMPLETE/);
      if (lateFailure) failCatalog(new Error("obsolete catalog failure"));
      else finishCatalog(catalog([]));
      await settle();
      assert.match(h.workspace.textContent, /COMPLETE/);
      assert.doesNotMatch(h.workspace.textContent, /obsolete catalog failure|No callable models are configured/);
      byText(h.workspace, "button", "Refresh").click(); await settle();
      assert.equal(reads, 3);
      assert.equal(byText(h.workspace, "button", "Refresh").disabled, false);
    } finally { mount.dispose(); }
  });
}

test("Library byte progress and inventory refresh keep the search panel mounted", async () => {
  const original=globalThis.setTimeout;
  let tick, releaseInventory, inventories=0;
  let activity=hubDownloads([hubDownloadEntry("downloading")]);
  globalThis.setTimeout=(fn,ms,...args)=>{
    if([2000,60000].includes(ms)){tick=fn;return 4242;}
    return original(fn,ms,...args);
  };
  let mount;
  try {
    const h=harness(async(path,{body})=>{
      if(path==="/models/catalog")return catalog();
      if(path==="/models/fleet")return presets();
      if(body.action==="downloads")return activity;
      if(body.action==="inventory"){
        if(++inventories===2)return new Promise(resolve=>{releaseInventory=resolve;});
        return hubInventory();
      }
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    mount=h.renderers.library();await settle();
    let draws=0;
    const replace=h.workspace.replaceChildren.bind(h.workspace);
    h.workspace.replaceChildren=(...nodes)=>{draws++;replace(...nodes);};
    tick();await settle();
    assert.equal(draws,0,"progress must preserve the search panel");
    draws=0;activity=hubDownloads([hubDownloadEntry("complete")]);
    tick();await settle();
    assert.equal(draws,0,"completion must preserve the search panel");
    assert.match(h.workspace.textContent,/COMPLETE/,"show completion before the slower inventory arrives");
    releaseInventory(hubInventory());await settle();
    assert.equal(draws,0,"fresh inventory must preserve the search panel");
    assert.match(h.workspace.textContent,/0 downloaded/);
  } finally {mount?.dispose();globalThis.setTimeout=original;}
});


test("Library suspension settles an aborted Hub action so resume can reload", async () => {
  let rejectSearch, catalogs=0;
  const h=harness(async(path,{body})=>{
    if(path==="/models/catalog"){catalogs++;return catalog();}
    if(path==="/models/fleet")return presets();
    if(body.action==="downloads")return hubDownloads();
    if(body.action==="inventory")return hubInventory();
    if(body.action==="search")return new Promise((_resolve,reject)=>{rejectSearch=reject;});
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount=h.renderers.library();
  try {
    await settle();
    byText(h.workspace,"button","Search Hugging Face").click();await settle();
    assert.equal(byText(h.workspace,"button","Refresh").disabled,true);
    mount.suspend();mount.resume();await settle();
    assert.equal(catalogs,2);
    assert.equal(byText(h.workspace,"button","Refresh").disabled,false);
    rejectSearch(new Error("obsolete search"));await settle();
    assert.doesNotMatch(h.workspace.textContent,/obsolete search/);
    assert.equal(byText(h.workspace,"button","Refresh activity").disabled,false);
  } finally {mount.dispose();}
});

test("DFlash rejects incomplete inputs and crossed draft plans, and disabling omits all new fields", async () => {
  let cross=false;
  const h=harness(async(path,{body})=>{
    if(body.action==="presets")return presets();
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_plan"){
      const plan=loadPlan(body.configuration);
      if(cross)plan.model.draft.binding={...plan.model.draft.binding,revision:"9".repeat(40)};
      return plan;
    }
    throw new Error(`Unexpected ${path}: ${body.action}`);
  });
  const mount=h.renderers.load();await settle();
  const set=(label,value)=>{const c=fieldControl(h.workspace,label);c.value=value;c.dispatch("input");};
  const toggle=value=>{const c=fieldControl(h.workspace,"Enable experimental DFlash");c.checked=value;c.dispatch("change");};
  const review=async()=>{byText(h.workspace,"button","Review load").click();await settle();};
  const plans=()=>h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  for(const [label,value]of[["Repository ID","Test/Target"],["Exact commit revision","1".repeat(40)],["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144"]])set(label,value);
  toggle(true);
  await review();assert.equal(plans().length,0);
  set("Draft repository ID","Test/Draft");set("Selected commit","main");
  await review();assert.equal(plans().length,0);
  set("Selected commit","8".repeat(40));set("DFlash tokens","17");
  await review();assert.equal(plans().length,0);
  set("DFlash tokens","8");await review();
  assert.equal(plans().length,1);
  assert.equal(plans()[0].options.body.configuration.engine_options.dflash_tokens,8);
  assert.match(h.workspace.textContent,/Draft snapshot/);
  assert.match(h.workspace.textContent,/Combined model files/);
  assert.match(h.workspace.textContent,/DFlash \/ 8 tokens \/ V2 runner/);
  assert.equal(descendants(h.workspace).some(n=>n.dataset?.modelLoadConfirm),true);
  cross=true;set("DFlash tokens","6");await review();
  assert.match(h.workspace.textContent,/crossed the requested draft/);
  assert.equal(descendants(h.workspace).some(n=>n.dataset?.modelLoadConfirm),false);
  cross=false;toggle(false);await review();
  const plain=plans().at(-1).options.body.configuration;
  assert.equal(Object.hasOwn(plain,"draft_model_binding"),false);
  assert.equal(Object.hasOwn(plain.engine_options,"dflash_tokens"),false);
  assert.equal(Object.hasOwn(plain.engine_options,"wsl_pin_memory"),false);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});


for (const refusal of [
  {status:404, code:"models.inference.route_not_found", message:"The selected local model route was not found"},
  {status:400, code:"models.invalid_request", message:"model tool parameters must be finite JSON"},
  {status:409, code:"models.inference.request_identity_conflict", message:"Check its earlier result before starting a new request"},
  {status:429, code:"models.inference.resource_not_admitted", message:"No provider call was started. Wait for free capacity, then review again."},
  {status:422, code:"models.inference.output_budget_exhausted", message:"The model reached the output token limit before finishing."}
]) test(`Playground allows a new review after a confirmed refusal or output limit (${refusal.code})`, async () => {
  let count = 0;
  const testHarness = harness(async (path, { body }) => {
    if (path === "/models/catalog") return catalog();
    if (path === "/models/inference") {
      count += 1;
      if (count === 1) throw Object.assign(new Error(refusal.message), refusal);
      return {session_id: body.session_id, request_id: body.request_id, status: "completed", replayed: false,
        result: {request_id: body.request_id, provider_id: "test.provider", requested_model: "worker-model",
          observed_model: "worker-model", content: "", finish_reason: "tool_calls", latency_ms: 1,
          tool_calls: [{call_id: "call-1", name: "lookup_item", arguments: {sku: "<SKU-914>"}}]}};
    }
    throw new Error(`unexpected ${path}`);
  });
  const mount = testHarness.renderers.playground();
  await settle();
  const run = async () => {
    byText(testHarness.workspace, "button", "Review request").click();
    const label = descendants(testHarness.workspace).find(node => node.tagName === "LABEL" && node.textContent.includes("Send this reviewed request to the model"));
    const consent = descendants(label).find(node => node.tagName === "INPUT");
    consent.checked = true; consent.dispatch("change");
    byText(testHarness.workspace, "button", "Send to model").click();
    await settle();
  };
  let prompt = fieldControl(testHarness.workspace, "Prompt");
  prompt.value = "Look up SKU-914."; prompt.dispatch("input");
  await run();
  assert.equal(count, 1);
  assert.ok(testHarness.workspace.textContent.includes(refusal.message));
  assert.equal(fieldControl(testHarness.workspace, "Prompt").disabled, false);
  assert.equal(byText(testHarness.workspace, "button", "Retry previous request"), null);
  prompt = fieldControl(testHarness.workspace, "Prompt");
  prompt.value = "Look up the corrected SKU-914."; prompt.dispatch("input");
  await run();
  assert.equal(count, 2);
  const calls = testHarness.application.calls.filter(call => call.path === "/models/inference");
  assert.notEqual(calls[0].options.body.messages[0].content, calls[1].options.body.messages[0].content);
  assert.match(testHarness.workspace.textContent, /lookup_item/);
  assert.match(testHarness.workspace.textContent, /<SKU-914>/);
  assert.match(testHarness.workspace.textContent, /not executed/i);
  mount.dispose();
});


for (const refreshCase of ["ok", "read_failure", "preset_removed", "preflight_deferred"]) test(`A confirmed load refreshes placement without losing its receipt (${refreshCase})`, async () => {
  let statusReads = 0, loads = 0;
  const h = harness(async (path, {body}) => {
    assert.equal(path, "/models/fleet");
    if (body.action === "presets") return presets(refreshCase === "preset_removed" && loads ? [] : undefined);
    if (body.action === "status") {
      statusReads += 1;
      if (refreshCase === "read_failure" && statusReads > 1) throw new Error("placement temporarily unavailable");
      return fleetStatus();
    }
    if (body.action === "load_plan") return loadPlan(body.configuration);
    if (body.action === "load") {
      loads += 1;
      if (refreshCase === "preflight_deferred") throw Object.assign(new Error("Not enough RAM"), {
        status: 409, code: "models.fleet.load_preflight_deferred"});
      return {schema_version: 1, action: "load", idempotent: false,
        plan_sha256: body.reviewed_plan_sha256, route: route()};
    }
    throw new Error(`unexpected ${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  for (const [label,value] of [["Repository ID","Test/ServiceModel"], ["Exact commit revision","1".repeat(40)],
    ["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144"]]) {
    const control=fieldControl(h.workspace,label); control.value=value; control.dispatch("input");
  }
  byText(h.workspace,"button","Review load").click(); await settle();
  const label=descendants(h.workspace).find(node=>node.tagName==="LABEL" && node.textContent.includes("I reviewed this exact plan"));
  const consent=label.querySelector("input"); consent.checked=true; consent.dispatch("change");
  byText(h.workspace,"button","Load reviewed route").click(); await settle();
  assert.equal(loads,1);
  if (refreshCase === "preflight_deferred") {
    assert.equal(statusReads,1);
    assert.doesNotMatch(h.workspace.textContent,/LOAD RECEIPT|outcome is unknown/);
    assert.match(h.workspace.textContent,/Not enough RAM.*No load was started/);
    assert.equal(h.notices.length,0);
    assert.equal(byText(h.workspace,"button","Review load").disabled,false);
    mount.dispose(); return;
  }
  assert.equal(statusReads,2);
  assert.match(h.workspace.textContent,/LOAD RECEIPT/);
  assert.doesNotMatch(h.workspace.textContent,/outcome is unknown/);
  assert.equal(h.notices.length,1);
  if(refreshCase === "read_failure") assert.match(h.workspace.textContent,/placement temporarily unavailable/);
  mount.dispose();
});


test("Playground exact transcript toggle retains its checkbox, disclosure and draft", async () => {
  const h=harness(async (path)=>{if(path==="/models/catalog") return catalog(); throw new Error("unexpected effect");});
  const mount=h.renderers.playground();await settle();
  const summary=byText(h.workspace,"summary","Advanced messages & tools");
  const advanced=summary.parentNode;advanced.open=true;
  const label=descendants(advanced).find(n=>n.tagName==="LABEL" && n.textContent.includes("Edit message history as JSON"));
  const toggle=label.querySelector("input");
  toggle.checked=true;toggle.dispatch("change");
  assert.equal(toggle.isConnected,true);
  assert.equal(advanced.open,true);
  const messages=fieldControl(h.workspace,"Messages JSON");
  messages.value='[{"role":"user","content":"fixture"}]';messages.dispatch("input");
  toggle.checked=false;toggle.dispatch("change");
  assert.equal(toggle.isConnected,true);
  toggle.checked=true;toggle.dispatch("change");
  assert.equal(fieldControl(h.workspace,"Messages JSON").value,messages.value);
  byText(h.workspace,"button","Review request").click();await settle();
  assert.match(h.workspace.textContent,/fixture/);
  assert.equal(h.application.calls.length,1,"toggle and local review must not invoke a model");
  mount.dispose();
});

test('Playground image transcript fields match message bounds without invoking a model during review',async()=>{
  const h=harness(async path=>{if(path==='/models/catalog')return catalog();throw new Error('unexpected model request');});
  const mount=h.renderers.playground();await settle();
  const summary=byText(h.workspace,'summary','Advanced messages & tools');summary.parentNode.open=true;
  const toggle=descendants(summary.parentNode).find(node=>node.tagName==='LABEL'&&node.textContent.includes('Edit message history as JSON')).querySelector('input');
  toggle.checked=true;toggle.dispatch('change');
  const messages=fieldControl(h.workspace,'Messages JSON');
  const id='sha256:'+'a'.repeat(64);
  messages.value=JSON.stringify([{role:'user',content:'Describe the saved image',image_artifact_ids:[id]}]);messages.dispatch('input');
  byText(h.workspace,'button','Review request').click();assert.match(h.workspace.textContent,/REQUEST PREVIEW/);
  assert.match(h.workspace.textContent,/image_artifact_ids/);
  for(const rows of [[{role:'system',content:'Invalid role for image',image_artifact_ids:[id]}],
    [{role:'user',content:'Too many',image_artifact_ids:[id,id,id]}],
    [{role:'user',content:'Bad ID',image_artifact_ids:['not-an-artifact']}],
    [{role:'user',content:'One',image_artifact_ids:[id,id]},{role:'user',content:'Another',image_artifact_ids:[id]}]]){
    messages.value=JSON.stringify(rows);messages.dispatch('input');byText(h.workspace,'button','Review request').click();
    assert.doesNotMatch(h.workspace.textContent,/REQUEST PREVIEW/);
  }
  assert.equal(h.application.calls.length,1);mount.dispose();
});

test("Playground preserves optional strict tool schemas and rejects invalid fields", async () => {
  const h=harness(async path=>{if(path==='/models/catalog') return catalog();throw new Error('unexpected dispatch');});
  const mount=h.renderers.playground();await settle();
  const prompt=fieldControl(h.workspace,'Prompt');prompt.value='Read the fixture';prompt.dispatch('input');
  const summary=byText(h.workspace,'summary','Advanced messages & tools');summary.parentNode.open=true;
  const tools=fieldControl(h.workspace,'Tools JSON');
  const definition={name:'lookup',description:'Read a test value',parameters:{type:'object',properties:{},required:[],additionalProperties:false}};
  for(const strict of [false,true,null]) {
    tools.value=JSON.stringify([{...definition,strict}]);tools.dispatch('input');
    byText(h.workspace,'button','Review request').click();
    assert.match(h.workspace.textContent,/REQUEST PREVIEW/);
    assert.match(h.workspace.textContent,new RegExp(`"strict": ${strict}`));
  }
  for(const invalid of [{...definition,strict:'true'},{...definition,unknown:true}]) {
    tools.value=JSON.stringify([invalid]);tools.dispatch('input');
    byText(h.workspace,'button','Review request').click();
    assert.doesNotMatch(h.workspace.textContent,/REQUEST PREVIEW/);
  }
  assert.equal(h.application.calls.length,1);mount.dispose();
});

test("Loaded explains temporarily reduced admissions without a model action", async () => {
  const current=route({capacity:4, active_invocation_count:2, available_capacity:2,
    resource_admission:{basis:"configured_ceiling_with_pressure_recovery", limit:2,
      active_dispatches:2, available:0, reduced:true, requires_fresh_headroom:true}});
  const h=harness(async(path,{body})=>{
    assert.equal(path,"/models/fleet");
    if(body.action==="routes") return {schema_version:1,routes:[current],
      configured_routes:[{route_ref:current.route_ref}],private_endpoints_exposed:false};
    if(body.action==="route_status") return current;
    throw new Error("unexpected model action");
  });
  const mount=h.renderers.loaded();await settle();
  assert.match(h.workspace.textContent,/0\/2 can start - recovering headroom/);
  byText(h.workspace,"button","Review release readiness").click();await settle();
  assert.match(h.workspace.textContent,/0 can start; current limit 2 of 4/);
  assert.equal(h.application.calls.length,2);
  mount.dispose();
});


for (const legacy of [false, true]) test(`Capacity distinguishes caller slots from shared model recovery (legacy=${legacy})`, async () => {
  const aggregate=fleetStatus();
  aggregate.configured_model_routes=[{
    route_ref:"model-route:worker",model:"shared-model",route_status_kind:"managed_private_worker",
    request_readiness_state:"resource_recovery_wait",health_state:"healthy",capacity:1,
    active_invocation_count:0,available_capacity:1,effective_available_capacity:0,
    queued_invocation_count:0,queueing_enabled:false,occupancy_ratio_millionths:0,endpoint_included:false,
    local_model_admission:{capacity:4,active_invocation_count:2,available_capacity:2,
      resource_admission:{basis:"configured_ceiling_with_pressure_recovery",limit:2,
        active_dispatches:2,available:0,reduced:true,requires_fresh_headroom:true}}
  }];
  aggregate.configured_model_route_count=1;
  if (legacy) {
    const row=aggregate.configured_model_routes[0];
    row.local_model_admission.resource_admission=null;
    row.effective_available_capacity=1;
    row.request_readiness_state="request_ready";
  }
  const h=harness(async(path,{body})=>{
    if(path==="/models/fleet" && body.action==="status") return aggregate;
    if(path==="/models/fleet" && body.action==="team_catalog") return teamCatalog();
    throw new Error("unexpected action");
  });
  const mount=h.renderers.capacity();await settle();
  assert.equal(h.errors.length,0);
  assert.match(h.workspace.textContent,legacy ? /Can start now1/ : /Can start now0/);
  assert.match(h.workspace.textContent,/Shared model slots busy2 \/ 4/);
  if (!legacy) assert.match(h.workspace.textContent,/Resource recovery wait/i);
  assert.ok(h.application.calls.every(call=>call.options.readOnly===true));
  mount.dispose();
});

test("SGLang load controls preserve context, pool and native options through a reviewed request", async () => {
  let sent = null;
  const sglang = preset({preset_id:"local.sglang-throughput",preset_ref:"local.sglang-throughput@1.0.0",display_name:"SGLang",component_ids:["inference.sglang"],selection_capabilities:["inference.sglang"]});
  const h = harness(async (path, {body}) => {
    if (body.action === "presets") return presets([sglang]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") {
      sent=structuredClone(body.configuration);
      const response=loadPlan(sent); response.runtime.component_id="inference.sglang";
      return response;
    }
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount=h.renderers.load(); await settle();
  assert.match(h.workspace.textContent,/SGLang engine controls/);
  assert.doesNotMatch(h.workspace.textContent,/Trust remote code/);
  for (const [label,value] of [["Repository ID","Test/ServiceModel"],["Exact commit revision","1".repeat(40)],
    ["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=12288"],
    ["Context tokens per request","32768"],["Requests at once","2"],["Shared token pool limit","65536"],
    ["Tool parser","qwen3_coder"],["SGLang watchdog seconds","900"],["Chunked prefill size","250"]]) {
    const field=fieldControl(h.workspace,label);field.value=value;field.dispatch("input");
  }
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(sent,null,"invalid prefill is rejected before transport");
  assert.match(h.workspace.textContent,/multiple of 128/);
  const chunk=fieldControl(h.workspace,"Chunked prefill size");chunk.value="2048";chunk.dispatch("input");
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(sent.engine,"sglang");assert.equal(sent.model_binding.kind,"huggingface_snapshot");
  assert.equal(sent.context_tokens,32768);assert.equal(sent.capacity,2);
  assert.equal(sent.engine_options.max_total_tokens,65536);
  assert.equal(sent.engine_options.watchdog_timeout_seconds,900);
  assert.equal(sent.engine_options.tool_parser,"qwen3_coder");
  assert.equal(sent.engine_options.gpu_memory_utilization_basis_points,8000);
  assert.equal(sent.engine_options.prefix_caching,true);
  assert.equal(Object.hasOwn(sent.engine_options,"trust_remote_code"),false);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  assert.deepEqual(h.errors,[]);mount.dispose();
});

test("Two-GPU TurboQuant4 review permits only Buun layer mode and preserves exact placement", async () => {
  const gpuA = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", gpuB = "GPU-11111111-2222-3333-4444-555555555555";
  const buun = preset({ preset_id: "local.llama-cpp-buun", preset_ref: "local.llama-cpp-buun@1.0.0",
    component_ids: ["inference.llama-cpp.buun"], selection_capabilities: ["inference.llama-cpp"], model_binding: "caller_supplied" });
  const h = harness(async (path, { body }) => {
    if (body.action === "presets") return presets([buun]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  const set = (label, value, event = "input") => {
    const shell = descendants(h.workspace).find(node => node.tagName === "LABEL" && node.textContent.startsWith(label));
    assert.ok(shell, label);
    const control = descendants(shell).find(node => ["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName));
    control.value = value; control.dispatch(event);
  };
  set("Engine preset", "local.llama-cpp-buun", "change");
  set("GGUF source", "huggingface_file", "change");
  for (const [name, value] of [["Repository ID", "Test/GGUF"], ["Exact commit revision", "1".repeat(40)],
    ["Repository filename", "model.gguf"], ["Verified file SHA-256", "2".repeat(64)],
    ["Stable GPU reservations", `${gpuB}=8192\n${gpuA}=12288`]]) set(name, value);
  set("GPU offload", "all", "change");
  set("Tensor split", "3,1");
  set("Cache precision", "turbo4", "change");
  const plans = () => h.application.calls.filter(call => call.options.body?.action === "load_plan");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1, h.workspace.textContent);
  assert.deepEqual(plans()[0].options.body.configuration.gpu_uuids, [gpuB, gpuA]);
  assert.deepEqual(plans()[0].options.body.configuration.engine_options.tensor_split, [3, 1]);
  assert.equal(plans()[0].options.body.configuration.engine_options.kv_cache_dtype, "turbo4");
  set("GPU split mode", "row", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1); assert.match(h.workspace.textContent, /one selected GPU/);
  set("GPU split mode", "layer", "change");
  set("Value cache", "turbo3_tcq", "change");
  byText(h.workspace, "button", "Review load").click(); await settle();
  assert.equal(plans().length, 1); assert.match(h.workspace.textContent, /one selected GPU/);
  assert.equal(h.application.calls.some(call => call.options.body?.action === "load"), false);
  assert.equal(h.errors.length, 0); mount.dispose();
});


test("Hub browses quantization branches and reviews other model formats at the resolved commit", async () => {
  const resolved = "a".repeat(40);
  const special = {filename:"model.ninfer",size_bytes:123,sha256:"b".repeat(64),kind:"metadata"};
  let changed = false;
  const h = harness(async (path, {body}) => {
    if (path === "/models/catalog") return catalog();
    if (body.action === "presets") return presets();
    if (body.action === "downloads") return hubDownloads();
    if (body.action === "inventory") return hubInventory();
    if (body.action === "search") return hubSearchResult();
    if (body.action === "info") {
      if (body.revision !== undefined) { assert.equal(body.revision,"SC_3.00bpw_H4"); changed = true; }
      return changed ? {...hubRepository(),revision:resolved,files:[special],file_count:1} : hubRepository();
    }
    if (body.action === "download_review") {
      assert.equal(body.revision,resolved); assert.deepEqual(body.filenames,["model.ninfer"]);
      return {...hubPlan(),revision:resolved,files:[special],known_total_bytes:123};
    }
    throw Error(`unexpected ${path}:${body.action}`);
  });
  const mount=h.renderers.library(); await settle();
  byText(h.workspace,"button","Search Hugging Face").click(); await settle();
  byText(h.workspace,"button","Browse exact files").click(); await settle();
  const rev=fieldControl(h.workspace,"Revision (optional)");rev.value="SC_3.00bpw_H4";rev.dispatch("input");
  byText(h.workspace,"button","Browse revision").click();await settle();
  assert.match(h.workspace.textContent,new RegExp(resolved));
  assert.equal(byText(h.workspace,"button","Review download"),null);
  const show=fieldControl(h.workspace,"Show supporting and other files");show.checked=true;show.dispatch("change");await settle();
  assert.match(h.workspace.textContent,/model\.ninfer/);
  byText(h.workspace,"button","Review download").click();await settle();
  assert.equal(byText(h.workspace,"button","Start reviewed download").disabled,true);
  assert.equal(h.application.calls.some(c=>c.path==="/models/hub/actions"),false);
  assert.deepEqual(h.errors,[]);mount.dispose();
});

for (const [id,build,controls,expected] of [
  ["local.llamampere","llamampere",[["Cache precision","sjkvarn4","change"]],{kv_cache_dtype:"sjkvarn4",kv_tail_tokens:1024}],
  ["local.beellama","beellama",[["Cache precision","kvarn5","change"],["Value cache","kvarn4","change"]],{kv_cache_dtype:"kvarn5",kv_cache_dtype_v:"kvarn4",kv_tail_tokens:1024}],
  ["local.llama-cpp-stock-next","stock",[["Speculative decoding","mtp","change"]],{speculation:"mtp"}],
  ["local.llama-cpp-expert-cache","expert-cache",[["GPU expert cache slots per layer","8","input"]],{cpu_expert_cache:8}],
]) test(`new optional native controls reach review unchanged: ${id}`, async () => {
  const offered=preset({preset_id:id,preset_ref:`${id}@1.0.0`,component_ids:["inference.test"],model_binding:"caller_supplied"});
  const h=harness(async (path,{body})=>{
    if(body.action==="presets")return presets([offered]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_plan")return loadPlan(body.configuration);
    throw new Error(`unexpected ${path} ${body.action}`);
  });
  const mount=h.renderers.load();await settle();
  const set=(label,value,event="input")=>{
    const shell=descendants(h.workspace).find(n=>n.tagName==="LABEL"&&n.textContent.startsWith(label));assert.ok(shell,label);
    const input=descendants(shell).find(n=>["INPUT","TEXTAREA","SELECT"].includes(n.tagName));input.value=value;input.dispatch(event);
  };
  set("Engine preset",id,"change");set("GGUF source","huggingface_file","change");
  for(const [k,v] of [["Repository ID","Test/GGUF"],["Exact commit revision","1".repeat(40)],["Repository filename","model.gguf"],["Verified file SHA-256","2".repeat(64)],["Stable GPU reservations","GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee=22528"]])set(k,v);
  set("GPU offload","all","change");
  for(const control of controls)set(...control);
  byText(h.workspace,"button","Review load").click();await settle();
  const calls=h.application.calls.filter(c=>c.options.body?.action==="load_plan");assert.equal(calls.length,1,h.workspace.textContent);
  const sent=calls[0].options.body.configuration;assert.equal(sent.runtime_build,build);
  for(const [k,v] of Object.entries(expected))assert.equal(sent.engine_options[k],v);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});

for (const [id,engine,expected] of [
  ["local.exllamav3","exllamav3",{kv_cache_dtype:"Q8",chunk_size:512,gpu_reserve_mib:2048}],
  ["local.ninfer-3090","ninfer",{kv_cache_dtype:"int8",prefill_chunk:256,host_kv_mib:256,greedy:true}],
  ["local.hyperqwen","vllm",{kv_cache_dtype:"bfloat16",enforce_eager:true,tool_parser:"qwen3_coder",reasoning_parser:"qwen3"}],
]) test(`specialized optional preset reviews its exact format and controls: ${id}`,async()=>{
  const offered=preset({preset_id:id,preset_ref:`${id}@1.0.0`,component_ids:["inference.test"],model_binding:"caller_supplied"});
  const h=harness(async(path,{body})=>{
    if(body.action==="presets")return presets([offered]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_plan")return loadPlan(body.configuration);
    throw Error(`unexpected ${path}:${body.action}`);
  });
  const mount=h.renderers.load();await settle();
  const set=(label,value,event="input")=>{
    const control=fieldControl(h.workspace,label);assert.ok(control,label);control.value=value;control.dispatch(event);
  };
  set("Engine preset",id,"change");
  set("Repository ID","Test/Model");set("Exact commit revision","1".repeat(40));
  set("Stable GPU reservations","GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee=22528");
  if(engine==="ninfer"){
    set("Repository filename","model.ninfer");set("Verified file SHA-256","2".repeat(64));
    set("Context tokens per request","16384");set("RAM MiB","8448");
  }
  byText(h.workspace,"button","Review load").click();await settle();
  const calls=h.application.calls.filter(c=>c.options.body?.action==="load_plan");assert.equal(calls.length,1,h.workspace.textContent);
  const config=calls[0].options.body.configuration;assert.equal(config.engine,engine);
  assert.equal(config.model_binding.kind,engine==="ninfer"?"huggingface_file":"huggingface_snapshot");
  for(const [key,value] of Object.entries(expected))assert.equal(config.engine_options[key],value);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  assert.deepEqual(h.errors,[]);mount.dispose();
});

test("NInfer refuses unsupported form limits before review and preserves entered ceilings", async () => {
  const id = "local.ninfer-3090";
  const offered = preset({preset_id:id, preset_ref:`${id}@1.0.0`, component_ids:["inference.ninfer-3090"], model_binding:"caller_supplied"});
  const h = harness(async (path, {body}) => {
    if (body.action === "presets") return presets([offered]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    throw Error(`unexpected ${path}:${body.action}`);
  });
  const mount = h.renderers.load(); await settle();
  const set = (label, value, event="input") => {
    const control=fieldControl(h.workspace,label); control.value=value; control.dispatch(event);
  };
  set("Engine preset",id,"change");
  assert.equal(fieldControl(h.workspace,"Context tokens per request").value,"32768");
  assert.equal(fieldControl(h.workspace,"RAM MiB").value,"8192");
  set("Repository ID","WarlaxZ/Qwen3.8-27B-NInfer-3090");
  set("Exact commit revision","d47f2732d369acaec76dc44228f67c72b081df2f");
  set("Repository filename","qwen3_8_27b.ninfer");
  set("Verified file SHA-256","7f2a0086a071ee932c66106e1552d118a85cfec8ddef13c67a54cd64abb39706");
  set("Stable GPU reservations","GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee=20480");
  const review = async () => { byText(h.workspace,"button","Review load").click(); await settle(); };
  const reviewCalls = () => h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  await review(); assert.match(h.workspace.textContent,/NInfer context.*16384/); assert.equal(reviewCalls().length,0);
  set("Context tokens per request","16384");
  await review(); assert.match(h.workspace.textContent,/NInfer requires at least 8448 MiB RAM/); assert.equal(reviewCalls().length,0);
  set("RAM MiB","8448");
  for (const [label,bad,good,message] of [
    ["Requests at once","3","2",/NInfer capacity.*2/],
    ["Prefill chunk","384","256",/Prefill chunk.*256/],
    ["Stable GPU reservations","GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee=20479","GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee=20480",/NInfer requires at least 20480 MiB/],
    ["Host KV MiB","512","256",/NInfer requires at least 8704 MiB RAM/],
  ]) {
    set(label,bad); await review(); assert.match(h.workspace.textContent,message); assert.equal(reviewCalls().length,0);
    assert.equal(fieldControl(h.workspace,label).value,bad);
    set(label,good);
  }
  await review(); assert.equal(reviewCalls().length,1,h.workspace.textContent);
  assert.equal(reviewCalls()[0].options.body.configuration.resource_request.ram_bytes,8448*1024**2);
  assert.equal(reviewCalls()[0].options.body.configuration.capacity,2);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  assert.deepEqual(h.errors,[]); mount.dispose();
});


for (const llama of [true, false]) {
  test(`capacity advice distinguishes ${llama ? 'shared llama' : 'per-request vLLM'} context`, async () => {
    const selected = llama ? preset({preset_id:"local.llama-cpp-stock",
      preset_ref:"local.llama-cpp-stock@1.0.0", component_ids:["inference.llama-cpp.stock"],
      selection_capabilities:["inference.llama-cpp"], model_binding:"caller_supplied"}) : preset();
    const h = harness(async (path, {body}) => {
      if (body.action === "presets") return presets([selected]);
      if (body.action === "status") return fleetStatus();
      if (body.action === "load_plan") return loadPlan(body.configuration);
      throw new Error(`unexpected ${path} ${body.action}`);
    });
    const mount = h.renderers.load(); await settle();
    const set = (label, value, event="input") => {
      const control = fieldControl(h.workspace,label); control.value=value; control.dispatch(event);
    };
    if (llama) set("GGUF source","huggingface_file","change");
    set("Repository ID","Test/Model"); set("Exact commit revision","1".repeat(40));
    set("Requests at once","4");
    set(llama ? "Shared context tokens" : "Context tokens per request","65536");
    if (llama) {
      set("Repository filename","model.gguf"); set("Verified file SHA-256","2".repeat(64));
    } else set("Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144");
    byText(h.workspace,"button","Review load").click(); await settle();
    assert.match(h.workspace.textContent, llama
      ? /4 concurrent sequences; planned budget 16,384 tokens per request/
      : /4 concurrent sequences; planned budget 65,536 tokens per request/);
    assert.match(h.workspace.textContent,/subject to runtime readback/);
    assert.equal(h.application.calls.some(c => c.options.body?.action === "load"),false);
    assert.deepEqual(h.errors,[]); mount.dispose();
  });
}


test("native effort remains optional, restores saved setup, and clears incompatible selections", async () => {
  const llama = id => preset({preset_id: id, preset_ref: `${id}@1.0.0`, display_name: id,
    component_ids: ["inference.llama-cpp.stock-next"], selection_capabilities: ["inference.llama-cpp"], model_binding: "caller_supplied"});
  let saved = null;
  const h = harness(async (_path, {body}) => {
    if (body.action === "presets") return presets([llama("local.llama-cpp-stock-next"), llama("local.llama-cpp-stock-cuda")]);
    if (body.action === "status") return fleetStatus();
    if (body.action === "load_plan") return loadPlan(body.configuration);
    if (body.action === "load_preset_save") {
      saved = {name: body.name, configuration: structuredClone(body.configuration), configuration_sha256: "a".repeat(64)};
      return {schema_version: 1, name: body.name, configuration_sha256: saved.configuration_sha256, saved: true, starts_models: false};
    }
    if (body.action === "load_presets") return {schema_version: 1, presets: saved ? [structuredClone(saved)] : [], starts_models: false, max_presets: 64};
    throw new Error(`Unexpected ${body.action}`);
  });
  let mount = h.renderers.load(); await settle();
  const set = (label, value, event = "input") => { const c = fieldControl(h.workspace, label); c.value = value; c.dispatch(event); };
  const toggle = value => { const c = fieldControl(h.workspace, "Enable tool template"); c.checked = value; c.dispatch("change"); };
  const plans = () => h.application.calls.filter(c => c.options.body?.action === "load_plan");
  const review = async () => { byText(h.workspace, "button", "Review load").click(); await settle(); };
  set("Engine preset", "local.llama-cpp-stock-next", "change");
  set("GGUF source", "huggingface_file", "change");
  for (const [label, value] of [["Repository ID", "Test/Native"], ["Exact commit revision", "1".repeat(40)],
    ["Repository filename", "native.gguf"], ["Verified file SHA-256", "2".repeat(64)],
    ["Stable GPU reservations", "GPU-11111111-2222-3333-4444-555555555555=6144"]]) set(label, value);
  toggle(true);
  assert.equal(fieldControl(h.workspace, "Native reasoning effort").value, "");
  await review();
  assert.equal(plans().length, 1);
  assert.equal(Object.hasOwn(plans().at(-1).options.body.configuration.engine_options, "reasoning_effort"), false);
  set("Reasoning mode", "on", "change");
  set("Reasoning budget", "1024");
  set("Native reasoning effort", "medium", "change");
  set("Setup name", "Native effort");
  byText(h.workspace, "button", "Save current setup").click(); await settle();
  assert.equal(saved.configuration.engine_options.reasoning_effort, "medium");
  assert.equal(saved.configuration.engine_options.reasoning_budget, 1024);
  mount.dispose(); mount = h.renderers.load(); await settle();
  byText(h.workspace, "button", "Show saved setups").click(); await settle();
  set("Saved setup", "Native effort", "change");
  byText(h.workspace, "button", "Apply setup").click(); await settle();
  assert.equal(fieldControl(h.workspace, "Native reasoning effort").value, "medium");
  await review();
  assert.deepEqual(plans().at(-1).options.body.configuration, saved.configuration);
  set("Reasoning mode", "off", "change");
  assert.equal(byText(h.workspace, "label", "Native reasoning effort"), null);
  set("Reasoning mode", "on", "change");
  assert.equal(fieldControl(h.workspace, "Native reasoning effort").value, "");
  set("Native reasoning effort", "low", "change");
  toggle(false); toggle(true);
  assert.equal(fieldControl(h.workspace, "Native reasoning effort").value, "");
  set("Native reasoning effort", "xhigh", "change");
  set("Engine preset", "local.llama-cpp-stock-cuda", "change");
  assert.equal(byText(h.workspace, "label", "Native reasoning effort"), null);
  await review();
  assert.equal(Object.hasOwn(plans().at(-1).options.body.configuration.engine_options, "reasoning_effort"), false);
  assert.equal(h.application.calls.some(c => c.options.body?.action === "load"), false);
  assert.equal(h.errors.length, 0); mount.dispose();
});


test("Strata single-file family exposes embedded MTP and reviews without old shard fields", async () => {
  const id="local.strata-qwen36", offered=preset({preset_id:id,preset_ref:`${id}@1.0.0`,component_ids:["inference.strata"],model_binding:"caller_supplied"});
  const h=harness(async (_path,{body})=>{
    if(body.action==="presets")return presets([offered]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_presets")return {schema_version:1,presets:[],starts_models:false,max_presets:64};
    if(body.action==="load_plan") {
      const result=loadPlan(body.configuration); result.runtime.component_id="inference.strata"; return result;
    }
    throw Error(`unexpected ${body.action}`);
  });
  const mount=h.renderers.load();await settle();
  const set=(label,value,event="input")=>{const c=fieldControl(h.workspace,label);assert.ok(c,label);c.value=value;c.dispatch(event);};
  set("Engine preset",id,"change");
  assert.equal(byText(h.workspace,"label","Second shard filename"),null);
  assert.equal(byText(h.workspace,"label","Table reading"),null);
  assert.equal(byText(h.workspace,"label","MTP draft repository"),null);
  assert.equal(fieldControl(h.workspace,"Embedded MTP tokens").value,"0");
  set("Repository ID","unsloth/Qwen3.6-35B-A3B-MTP-GGUF");
  set("Exact commit revision","1".repeat(40));
  set("Repository filename","Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf");
  set("Verified file SHA-256","2".repeat(64));
  byText(h.workspace,"button","Use starting resource profile").click();await settle();
  assert.equal(fieldControl(h.workspace,"RAM MiB").value,"49152");
  set("Embedded MTP tokens","2","change");
  byText(h.workspace,"button","Review load").click();await settle();
  const plans=h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  assert.equal(plans.length,1,h.workspace.textContent);
  const config=plans[0].options.body.configuration;
  assert.equal(config.preset_ref,id);
  assert.equal(config.engine_options.speculation_tokens,2);
  assert.equal(Object.hasOwn(config,"companion_model_binding"),false);
  assert.equal(Object.hasOwn(config,"draft_model_binding"),false);
  assert.equal(Object.hasOwn(config.engine_options,"ple_io"),false);
  assert.ok(byText(h.workspace,"button","Load reviewed route"));
  assert.equal(h.errors.length,0);mount.dispose();
});

test("Strata recipe reviews both exact shards and MTP, preserves budgets and restores saved setup", async () => {
  const id="local.strata", offered=preset({preset_id:id,preset_ref:`${id}@1.0.0`,component_ids:["inference.strata"],model_binding:"caller_supplied"});
  let saved=null, crossed=false;
  const h=harness(async (_path,{body})=>{
    if(body.action==="presets")return presets([offered]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_presets")return {schema_version:1,presets:saved?[structuredClone(saved)]:[],starts_models:false,max_presets:64};
    if(body.action==="load_preset_save") { saved={name:body.name,configuration:body.configuration,configuration_sha256:"9".repeat(64),updated_at_ns:1};return {schema_version:1,name:body.name,configuration_sha256:saved.configuration_sha256,saved:true,starts_models:false}; }
    if(body.action==="load_plan") {
      const r=loadPlan(body.configuration);
      r.runtime.component_id="inference.strata";
      r.model.companion={binding:structuredClone(body.configuration.companion_model_binding),content_identity_sha256:"8".repeat(64),size_bytes:2048};
      r.model.total_size_bytes=3072+(body.configuration.draft_model_binding?512:0);
      if(crossed)r.model.companion.binding.sha256="0".repeat(64);
      return r;
    }
    throw Error(`unexpected ${body.action}`);
  });
  let mount=h.renderers.load();await settle();
  const set=(label,value,event="input")=>{const c=fieldControl(h.workspace,label);assert.ok(c,label);c.value=value;c.dispatch(event);};
  const plans=()=>h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  set("Engine preset",id,"change");
  byText(h.workspace,"button","Use tested Strata model recipe").click();await settle();
  assert.equal(fieldControl(h.workspace,"RAM MiB").value,"8192");
  assert.equal(fieldControl(h.workspace,"Process slots").value,"1");
  set("Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=22528");
  byText(h.workspace,"button","Review load").click();await settle();assert.equal(plans().length,0);
  byText(h.workspace,"button","Use tested resource profile").click();await settle();
  assert.equal(fieldControl(h.workspace,"RAM MiB").value,"28672");
  assert.equal(fieldControl(h.workspace,"CPU cores reserved").value,"4");
  assert.equal(fieldControl(h.workspace,"Process slots").value,"4");
  set("CPU cores reserved","1.001");
  set("RAM MiB","32768");set("Process slots","8");set("Context tokens per request","16384");
  set("Table reading","mmap","change");
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(plans().length,1,h.workspace.textContent);
  const c=plans()[0].options.body.configuration;
  assert.equal(c.resource_request.cpu_millicores,1001,'decimal cores convert exactly without floating point drift');
  assert.equal(c.engine,"strata");assert.equal(c.companion_model_binding.repository_id,c.model_binding.repository_id);
  assert.match(c.companion_model_binding.filename,/-00002-of-00002\.gguf$/);
  assert.equal(c.draft_model_binding.filename,"mtp-q2_0.gguf");
  assert.equal(c.engine_options.speculation_tokens,4);
  assert.equal(c.engine_options.ple_io,"mmap");
  assert.ok(byText(h.workspace,"button","Load reviewed route"));
  assert.match(h.workspace.textContent,/MTP \/ 4 tokens/);
  set("Setup name","Strata setup");byText(h.workspace,"button","Save current setup").click();await settle();
  mount.dispose();mount=h.renderers.load();await settle();
  byText(h.workspace,"button","Show saved setups").click();await settle();
  set("Saved setup","Strata setup","change");byText(h.workspace,"button","Apply setup").click();await settle();
  byText(h.workspace,"button","Review load").click();await settle();
  assert.deepEqual(plans().at(-1).options.body.configuration,saved.configuration);
  delete saved.configuration.engine_options.ple_io;
  mount.dispose();mount=h.renderers.load();await settle();
  byText(h.workspace,"button","Show saved setups").click();await settle();
  set("Saved setup","Strata setup","change");byText(h.workspace,"button","Apply setup").click();await settle();
  assert.equal(fieldControl(h.workspace,"Table reading").value,"direct");
  set("MTP speculation tokens","0","change");
  assert.equal(byText(h.workspace,"label","MTP draft repository"),null);
  byText(h.workspace,"button","Review load").click();await settle();
  assert.equal(Object.hasOwn(plans().at(-1).options.body.configuration,"draft_model_binding"),false);
  crossed=true;
  byText(h.workspace,"button","Review load").click();await settle();
  assert.match(h.workspace.textContent,/crossed the requested companion/);
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);
  mount.dispose();
});


for (const engine of ["tqllm", "magnitude"]) test(`${engine} reviews exact bindings and restores native setup without starting it`, async () => {
  const id=`local.${engine}`,offered=preset({preset_id:id,preset_ref:`${id}@1.0.0`,component_ids:[`inference.${engine}`],model_binding:"caller_supplied"});
  let saved=null;
  const h=harness(async (_path,{body})=>{
    if(body.action==="presets")return presets([offered]);
    if(body.action==="status")return fleetStatus();
    if(body.action==="load_presets")return {schema_version:1,presets:saved?[structuredClone(saved)]:[],starts_models:false,max_presets:64};
    if(body.action==="load_preset_save") {saved={name:body.name,configuration:body.configuration,configuration_sha256:"9".repeat(64),updated_at_ns:1};return {schema_version:1,name:body.name,configuration_sha256:saved.configuration_sha256,saved:true,starts_models:false};}
    if(body.action==="load_plan") {const r=loadPlan(body.configuration);r.runtime.component_id=`inference.${engine}`;
      // The real backend reports 16K per slot for this two-slot 32K tq arena.
      if(engine==="tqllm") {r.resource_advice.request_context_tokens=16384;r.resource_advice.configured_token_slots=32768;
        if(body.configuration.companion_model_binding) {r.model.companion={binding:structuredClone(body.configuration.companion_model_binding),content_identity_sha256:"8".repeat(64),size_bytes:256};r.model.total_size_bytes=1792;}}
      return r;}
    throw Error(`unexpected ${body.action}`);
  });
  let mount=h.renderers.load();await settle();
  const set=(label,value,event="input")=>{const c=fieldControl(h.workspace,label);assert.ok(c,label);c.value=value;c.dispatch(event);};
  const plans=()=>h.application.calls.filter(c=>c.options.body?.action==="load_plan");
  set("Engine preset",id,"change");
  for(const [label,value]of [["Repository ID","Test/GGUF"],["Exact commit revision","1".repeat(40)],["Repository filename","model.gguf"],["Verified file SHA-256","2".repeat(64)],["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=22528"]])set(label,value);
  byText(h.workspace,"button","Review load").click();await settle();assert.equal(plans().length,0,"one process slot must not review");
  set("Process slots","4");set("Requests at once","2");
  set(engine==="tqllm"?"Shared context tokens":"Context tokens per request","32768");
  if(engine==="tqllm") for(const [label,value] of [["GPU memory left free (MiB)","1536"],["Prompt chunk (tokens)","512"],["Matrix batch rows","4096"],["Cached GPU graphs","16"]]) set(label,value);
  byText(h.workspace,"button","Review load").click();await settle();assert.equal(plans().length,1,h.workspace.textContent);
  const c=plans()[0].options.body.configuration;
  assert.equal(c.engine,engine);assert.equal(c.resource_request.process_slots,4);assert.equal(c.capacity,2);
  if(engine==="tqllm") {
    assert.equal(c.engine_options.prompt_caching,false);
    assert.deepEqual([c.engine_options.gpu_reserve_mib,c.engine_options.prefill_chunk,c.engine_options.gemm_rows,c.engine_options.graph_cache],[1536,512,4096,16]);
  }
  else assert.equal(c.served_model_id,"hf:Test/GGUF/model.gguf");
  set("Setup name",`${engine} saved`);byText(h.workspace,"button","Save current setup").click();await settle();
  mount.dispose();mount=h.renderers.load();await settle();
  byText(h.workspace,"button","Show saved setups").click();await settle();
  set("Saved setup",`${engine} saved`,"change");byText(h.workspace,"button","Apply setup").click();await settle();
  byText(h.workspace,"button","Review load").click();await settle();assert.deepEqual(plans().at(-1).options.body.configuration,saved.configuration);
  if(engine==="tqllm") {
    const draftToggle=byText(h.workspace,"label","Use a downloaded DFlash2 draft and vocabulary").querySelector("input");draftToggle.checked=true;draftToggle.dispatch("change");await settle();
    byText(h.workspace,"button","Use tested Qwen draft identities").click();await settle();
    byText(h.workspace,"button","Review load").click();await settle();
    assert.match(h.workspace.textContent,/DFlash2 \/ native default/);assert.match(h.workspace.textContent,/Vocabulary/);assert.doesNotMatch(h.workspace.textContent,/undefined tokens/);
  }
  assert.equal(h.application.calls.some(c=>c.options.body?.action==="load"),false);assert.equal(h.errors.length,0);mount.dispose();
});

for (const engine of ["tqllm", "magnitude"]) test(`${engine} loaded view keeps the per-request limit distinct from total context`, async () => {
  const current=route({engine,runtime_build:engine,context_tokens:32768,request_context_tokens:16384,
    capacity:2,available_capacity:2});
  const h=harness(async (_path,{body})=>{
    assert.equal(body.action,"routes");
    return {schema_version:1,routes:[current],configured_routes:[{route_ref:current.route_ref}],private_endpoints_exposed:false};
  });
  const mount=h.renderers.loaded();await settle();
  if(engine==="tqllm") {
    assert.match(h.workspace.textContent,/Shared context32,768/);
    assert.match(h.workspace.textContent,/Budget per request16,384/);
  } else assert.match(h.workspace.textContent,/Context per request16,384/);
  assert.doesNotMatch(h.workspace.textContent,/Context per request32,768/);
  assert.equal(h.errors.length,0);mount.dispose();
});
test("conversation quote memory can be made before the reply", async () => {
  // Source208: after the reply is the default and is left out of the saved settings.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Conversation quote memory";
  const timing = keyInput(t.workspace, label);
  assert.equal(timing.value, "");  // After the reply, the default.
  timing.value = "before"; timing.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.quote_memory_after_reply, false);
  const after = keyInput(t.workspace, label); after.value = ""; after.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "quote_memory_after_reply"), false);
  mount.dispose();
});

test("the background routing window is saved as days and blank keeps the default", async () => {
  // Source216: blank is left out of the saved settings (7 days); 0 is saved.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Agents moved in the background (days)";
  const days = keyInput(t.workspace, label);
  assert.equal(days.value, "");
  days.value = "0"; days.dispatch("input");  // Number fields save on input.
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.routing_update_recent_days, 0);
  const again = keyInput(t.workspace, label); again.value = ""; again.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "routing_update_recent_days"), false);
  mount.dispose();
});

test("the network wait is saved as seconds and blank keeps the default", async () => {
  // Source253: blank is left out of the saved settings (180 seconds); 0 is saved and turns waiting off.
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const label = "Wait for the network before switching models (seconds)";
  const seconds = keyInput(t.workspace, label);
  assert.equal(seconds.value, "");
  seconds.value = "0"; seconds.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.network_wait_seconds, 0);
  const again = keyInput(t.workspace, label); again.value = ""; again.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(Object.hasOwn(saved.settings, "network_wait_seconds"), false);
  mount.dispose();
});


test("Full auto stops ask by default, run only when chosen, and never asks needs UNLOCK", async () => {
  // Source218: each stop is a select; the master is a typed word; the running state shows a warning.
  let value = { ...harnessSettingsStatus(), full_auto_stops: { never_asks: true, runs_without_asking: [] } };
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  assert.ok(byText(t.workspace, "p", "Running now: Full auto never asks. Every stop runs without asking until you clear the field above and restart."));
  const writeBack = keyInput(t.workspace, "Full auto writing back into your folders");
  assert.equal(writeBack.value, "");  // Ask me, the default.
  writeBack.value = "run"; writeBack.dispatch("change");
  const stops = keyInput(t.workspace, "Full auto stopping runtimes"); stops.value = "run"; stops.dispatch("change");
  const master = keyInput(t.workspace, "Full auto never asks"); master.value = "unlock"; master.dispatch("input");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.deepEqual(saved.settings.full_auto_skip_stops, ["runtime_stops", "write_back"]);
  assert.equal(Object.hasOwn(saved.settings, "full_auto_never_asks"), false);  // Only the exact word turns it on.
  const again = keyInput(t.workspace, "Full auto never asks"); again.value = "UNLOCK"; again.dispatch("input");
  for (const label of ["Full auto writing back into your folders", "Full auto stopping runtimes"]) {
    const select = keyInput(t.workspace, label); select.value = ""; select.dispatch("change");
  }
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.equal(saved.settings.full_auto_never_asks, "UNLOCK");
  assert.equal(Object.hasOwn(saved.settings, "full_auto_skip_stops"), false);
  mount.dispose();
});


test("the repo-copy level is a fifth stop switch and the warning names it", async () => {
  // Source219
  let value = harnessSettingsStatus();
  let saved;
  const t = harness(async (_path, { body }) => {
    if (body.action === "endpoints.status") return value;
    saved = structuredClone(body);
    value = harnessSettingsStatus(1, body.settings);
    return { schema_version: 1, saved: value.harness.saved };
  });
  const mount = t.renderers.connections(); await settle();
  const copies = keyInput(t.workspace, "Full auto editing your repo copies");
  assert.equal(copies.value, "");
  copies.value = "run"; copies.dispatch("change");
  byText(t.workspace, "button", "Save harness settings").click(); await settle();
  assert.deepEqual(saved.settings.full_auto_skip_stops, ["workspace_edits"]);
  mount.dispose();
});


// Linux portable: the WSL pinned-memory opt-in is a WSL setting. On a Linux host (the UI session says "linux") the
// DFlash form neither shows it nor sends it; on Windows (or a client that does not say) it shows as before.
for (const host of ["windows", "linux", null]) {
  test(`DFlash shows the WSL pinned-memory opt-in only off a Linux host (${host ?? "not said"})`, async () => {
    const h=harness(async(path,{body})=>{
      if(body.action==="presets")return presets();
      if(body.action==="status")return fleetStatus();
      if(body.action==="load_plan")return loadPlan(body.configuration);
      throw new Error(`Unexpected ${path}: ${body.action}`);
    });
    if (host !== null) h.application.hostPlatform = () => host;
    const mount=h.renderers.load();await settle();
    const set=(label,value)=>{const c=fieldControl(h.workspace,label);c.value=value;c.dispatch("input");};
    for(const [label,value]of[["Repository ID","Test/Target"],["Exact commit revision","1".repeat(40)],["Stable GPU reservations","GPU-11111111-2222-3333-4444-555555555555=6144"]])set(label,value);
    const enableDraft=fieldControl(h.workspace,"Enable experimental DFlash");enableDraft.checked=true;enableDraft.dispatch("change");
    for(const [label,value]of[["Draft repository ID","Test/Draft"],["Selected commit","8".repeat(40)],["DFlash tokens","6"]])set(label,value);
    const shown=descendants(h.workspace).some(n=>n.tagName==="LABEL"&&n.textContent.includes("Allow WSL pinned memory"));
    assert.equal(shown,host!=="linux");
    assert.equal(/On WSL, DFlash requires/.test(h.workspace.textContent),host!=="linux");
    if(shown){const pin=fieldControl(h.workspace,"Allow WSL pinned memory");pin.checked=true;pin.dispatch("change");}
    byText(h.workspace,"button","Review load").click();await settle();
    const options=h.application.calls.find(c=>c.options.body?.action==="load_plan").options.body.configuration.engine_options;
    assert.equal(options.dflash_tokens,6);
    assert.equal(options.wsl_pin_memory,host==="linux"?undefined:true);
    mount.dispose();
  });
}


test("CPU-only host explains CPU fallback for optional GPU presets and names the selected engine for required GPU presets", async () => {
  const cudaOptionalPreset = preset({
    preset_id: "local.llama-cpp-stock-cuda",
    preset_ref: "local.llama-cpp-stock-cuda@1.0.0",
    display_name: "Local llama.cpp stock CUDA",
    component_ids: ["inference.llama-cpp.stock-cuda"],
    selection_capabilities: ["inference.llama-cpp"],
    model_binding: "caller_supplied"
  });
  const sglangRequiredPreset = preset({
    preset_id: "local.sglang-throughput",
    preset_ref: "local.sglang-throughput@1.0.0",
    display_name: "Local SGLang throughput",
    component_ids: ["inference.sglang"],
    selection_capabilities: ["inference.sglang"],
    model_binding: "caller_supplied"
  });
  const cpuOnlyFleet = fleetStatus();
  cpuOnlyFleet.resources.total_resources.vram_bytes_by_device = {};
  cpuOnlyFleet.resources.reserved_resources.vram_bytes_by_device = {};
  const h = harness(async (path, { body }) => {
    if (path !== "/models/fleet") throw new Error(`unexpected ${path}`);
    if (body.action === "presets") return presets([cudaOptionalPreset, sglangRequiredPreset]);
    if (body.action === "status") return cpuOnlyFleet;
    throw new Error(`unexpected action ${body.action}`);
  });
  const mount = h.renderers.load();
  await settle();

  // Optional GPU preset on CPU-only host: explains CPU fallback, does not claim vLLM, manual GPU stays collapsed
  const manualOptional = descendants(h.workspace).find(
    (n) => n.tagName === "DETAILS" && n.textContent.startsWith("Manual GPU reservations (advanced)")
  );
  assert.ok(manualOptional);
  assert.equal(manualOptional.open, false);
  assert.match(h.workspace.textContent, /CPU fallback is available|run on CPU/i);
  assert.doesNotMatch(h.workspace.textContent, /vLLM requires an explicit stable GPU reservation/);

  // Switch to SGLang (gpuPolicy === "required"): names SGLang (not vLLM) and opens manual GPU reservations
  const engine = fieldControl(h.workspace, "Engine preset");
  engine.value = "local.sglang-throughput";
  engine.dispatch("change");
  const manualRequired = descendants(h.workspace).find(
    (n) => n.tagName === "DETAILS" && n.textContent.startsWith("Manual GPU reservations (advanced)")
  );
  assert.ok(manualRequired);
  assert.equal(manualRequired.open, true);
  assert.match(manualRequired.textContent, /SGLang requires an explicit stable GPU reservation/);
  assert.doesNotMatch(manualRequired.textContent, /vLLM requires an explicit stable GPU reservation/);
  mount.dispose();
});
