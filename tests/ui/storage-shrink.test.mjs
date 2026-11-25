import assert from "node:assert/strict";
import test from "node:test";

import { createSettingsWorkspaceRenderers } from "../../src/agent_rocko/ui/settings-workspaces.js";
import { createStoragePanel, storageShrinkConfirmText } from "../../src/agent_rocko/ui/storage-panel.js";

// The Storage panel's "Give disk space back to Windows" section: read when opened; requests go to the server, which
// leaves them for the Windows guardian. Same small DOM stand-in as storage-panel.test.mjs.
class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this._text = ""; this.dataset = {}; this.listeners = {};
    this.disabled = false; this.hidden = false; this.checked = false; this.value = ""; this.className = ""; this.open = false;
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c?.textContent ?? String(c)).join(""); }
  append(...c) { this.children.push(...c); }
  prepend(...c) { this.children.unshift(...c); }
  replaceChildren(...c) { this._text = ""; this.children = [...c]; }
  addEventListener(name, f) { this.listeners[name] = f; }
  setAttribute() {}
}

function all(node, test, out = []) {
  if (test(node)) out.push(node);
  for (const child of node.children ?? []) if (child?.children) all(child, test, out);
  return out;
}
const buttonNamed = (root, text) => all(root, (n) => n.tagName === "BUTTON" && n.textContent === text)[0];
const tick = (root, disk) => all(root, (n) => n.tagName === "INPUT" && n.dataset.shrinkDisk === disk)[0];
const section = (root) => all(root, (n) => n.dataset.storageShrink === "true")[0];
async function settle() { for (let i = 0; i < 8; i += 1) await new Promise((r) => setImmediate(r)); }

const GB = 10 ** 9;
const STATUS = { schema_version: 1, running: null, last_inventory: null, last_plan: null, last_apply: null, last_error: null,
  keep_settings: { readable: true }, freed_by_cleanups: { readable: true, freed_bytes: 0 }, categories: [], mutates: false };
const FACTS = "A shrink reads the whole disk file. Agent Rocko cannot be started until it ends, and it cannot be stopped halfway.";
const row = (disk, name, back, minutes, needsSafetyCopy = false) => ({
  disk, name, file_bytes: 84_660_000_000, can_come_back_bytes: back, minutes, needs_safety_copy: needsSafetyCopy,
  choosable: Number.isSafeInteger(back) && back >= 2 ** 30, pending: false,
  words: `Disk file 85 GB. ${back === null ? "Not known yet." : `About ${Math.round(back / GB)} GB can come back.`}`
});
const SHRINK = { schema_version: 1, available: true, takes_requests: true, automatic: "off", automatic_requested: null,
  pending_once: null, facts: FACTS,
  disks: [row("app", "Main disk", 28 * GB, 2, true), row("runtimes", "Runtime disk", GB / 2, 1), row("models", "Model disk", 7 * GB, 7)] };

function harness({ shrink = SHRINK, confirmAnswer = true, shutdown = null, applied = null, fromSettings = false } = {}) {
  const calls = [], confirms = [];
  let current = structuredClone(shrink);
  const applicationClient = { async invoke(path, { body, readOnly }) {
    calls.push({ path, body, readOnly });
    if (path === "/models/fleet") return { harness: { saved: { revision: 1, settings: {} } } };
    if (body.action === "status") return { ...STATUS, last_apply: applied };
    if (body.action === "shrink_status") return current;
    if (body.action === "shrink") {
      current = { ...current, pending_once: body.cancel ? null : body.disks ? { disks: body.disks, restart: body.restart, taken: false } : current.pending_once,
        automatic_requested: body.automatic ?? current.automatic_requested };
      return current;
    }
    throw new Error("unexpected");
  } };
  const confirm = (text) => { confirms.push(text); return confirmAnswer; };
  let panel;
  if (fromSettings) {
    window.confirm = confirm;
    const root = new Node("main");
    const read = async () => ({});
    const renderers = createSettingsWorkspaceRenderers({
      panel: () => root, navigate: () => {}, reportError: (_context, error) => { throw error; },
      apiClient: { discover: read, manifest: read },
      componentsClient: { firstRun: read, state: read, capabilities: read, updates: read },
      settingsClient: { readEffective: read },
      operationsClient: { readTelemetryStorage: async () => null, readHarnessStorage: async () => null },
      applicationClient, shutdown
    });
    const mount = renderers.system();
    panel = { element: root, dispose: mount.dispose };
  } else {
    panel = createStoragePanel({ applicationClient, confirm,
      setTimer: () => 0, clearTimer: () => {}, makeId: () => "keep-1", shutdown });
  }
  return { panel, calls, confirms, shrinkCalls: () => calls.filter((c) => ["shrink", "shrink_status"].includes(c.body.action)) };
}

async function opened(h) {
  await settle();
  const box = section(h.panel.element);
  box.open = true;
  box.listeners.toggle();
  await settle();
  return box;
}

function withDocument(run) {
  return async () => {
    const previousDocument = globalThis.document;
    const previousWindow = globalThis.window;
    globalThis.document = { createElement: (tag) => new Node(tag) };
    globalThis.window = {};
    try { await run(); } finally {
      globalThis.document = previousDocument;
      globalThis.window = previousWindow;
    }
  };
}

test("the section reads nothing until it is opened, then shows each disk and pre-ticks only what is worth it", withDocument(async () => {
  const h = harness();
  await settle();
  assert.deepEqual(h.shrinkCalls(), []);
  assert.doesNotMatch(h.panel.element.textContent, /shrink/i);
  await opened(h);
  assert.deepEqual(h.shrinkCalls().map((c) => [c.body.action, c.readOnly]), [["shrink_status", true]]);
  const text = h.panel.element.textContent;
  assert.match(text, /Main disk.*Disk file 85 GB\. About 28 GB can come back/s);
  assert.equal(tick(h.panel.element, "app").checked, true);
  assert.equal(tick(h.panel.element, "models").checked, true);
  assert.equal(tick(h.panel.element, "runtimes").checked, false);
  assert.equal(tick(h.panel.element, "runtimes").disabled, true);
  assert.equal(buttonNamed(h.panel.element, "Shrink at the next close").disabled, false);
  assert.equal(buttonNamed(h.panel.element, "Close Agent Rocko and shrink now"), undefined, "no shutdown, no second button");
  const automatic = all(h.panel.element, (n) => n.dataset.field === "shrink_automatic")[0];
  assert.equal(automatic.checked, false);
  assert.match(text, /Also shrink by itself at close when it is worth the wait/);
  assert.match(text, /cannot be stopped halfway/);
}));

test("a disk below 1 GB per minute can still be ticked by hand", withDocument(async () => {
  const h = harness({ shrink: { ...SHRINK, disks: [
    row("runtimes", "Runtime disk", 7 * GB - 1, 7), row("models", "Model disk", 20 * GB, null)
  ] } });
  await opened(h);
  const runtime = tick(h.panel.element, "runtimes");
  assert.equal(runtime.checked, false);
  assert.equal(runtime.disabled, false);
  assert.equal(tick(h.panel.element, "models").checked, false);
  const later = buttonNamed(h.panel.element, "Shrink at the next close");
  assert.equal(later.disabled, true);
  runtime.checked = true;
  runtime.listeners.change();
  assert.equal(later.disabled, false);
  await later.listeners.click();
  assert.deepEqual(h.shrinkCalls().at(-1).body, { action: "shrink", disks: ["runtimes"], restart: false });
}));

test("shrink at the next close confirms the total time and the warnings, then shows the request with Cancel", withDocument(async () => {
  const h = harness();
  await opened(h);
  const models = tick(h.panel.element, "models");
  models.checked = false; models.listeners.change();
  buttonNamed(h.panel.element, "Shrink at the next close").listeners.click();
  await settle();
  assert.equal(h.confirms.length, 1);
  assert.match(h.confirms[0], /^Give disk space back to Windows the next time Agent Rocko closes:\nMain disk: about 28 GB comes back, about 2 minutes, including a one-time safety copy of the main disk, and it can take longer\./);
  assert.match(h.confirms[0], /In all, about 2 minutes, including a one-time safety copy of the main disk, and it can take longer\./);
  assert.match(h.confirms[0], /size of the disk file and how much space comes back\. It can take from minutes to hours\./);
  assert.match(h.confirms[0], /cannot be started until it ends, and it cannot be stopped halfway\. Do not unplug the drive or shut down Windows meanwhile\. The main disk gets a safety copy before its first shrink\./);
  const asked = h.shrinkCalls().at(-1);
  assert.deepEqual(asked.body, { action: "shrink", disks: ["app"], restart: false });
  assert.equal(asked.readOnly, false);
  assert.match(h.panel.element.textContent, /Requested: main disk, the next time Agent Rocko closes\. The Windows guardian has not taken the request yet\./);
  buttonNamed(h.panel.element, "Cancel").listeners.click();
  await settle();
  assert.deepEqual(h.shrinkCalls().at(-1).body, { action: "shrink", cancel: true });
  assert.equal(h.confirms.length, 1, "cancelling needs no confirm");
  assert.doesNotMatch(h.panel.element.textContent, /Requested:/);
}));

test("Settings System passes through the shutdown callback and opens it after requesting a shrink with restart", withDocument(async () => {
  let shutdowns = 0;
  const declined = harness({ confirmAnswer: false, shutdown: () => { shutdowns += 1; } });
  await opened(declined);
  buttonNamed(declined.panel.element, "Close Agent Rocko and shrink now").listeners.click();
  await settle();
  assert.equal(declined.shrinkCalls().some((c) => c.body.action === "shrink"), false);
  assert.equal(shutdowns, 0);
  const h = harness({ fromSettings: true, shutdown: () => {
    assert.deepEqual(h.shrinkCalls().at(-1).body, { action: "shrink", disks: ["app", "models"], restart: true });
    shutdowns += 1;
  } });
  try {
    await opened(h);
    await buttonNamed(h.panel.element, "Close Agent Rocko and shrink now").listeners.click();
    assert.match(h.confirms[0], /^Close Agent Rocko now and give disk space back to Windows:/);
    assert.match(h.confirms[0], /In all, about 9 minutes.*\nAgent Rocko starts again by itself when it is done\./s);
    assert.equal(shutdowns, 1);
  } finally {
    h.panel.dispose();
  }
}));

test("the automatic switch is off by default and asks once with the facts before turning on", withDocument(async () => {
  const h = harness();
  await opened(h);
  const automatic = () => all(h.panel.element, (n) => n.dataset.field === "shrink_automatic")[0];
  automatic().checked = true;
  await automatic().listeners.change();
  await settle();
  assert.match(h.confirms[0], /worth the wait\?\nA shrink reads the whole disk file/);
  assert.deepEqual(h.shrinkCalls().at(-1).body, { action: "shrink", automatic: "on" });
  assert.equal(automatic().checked, true);
  automatic().checked = false;
  await automatic().listeners.change();
  await settle();
  assert.equal(h.confirms.length, 1);
  assert.deepEqual(h.shrinkCalls().at(-1).body, { action: "shrink", automatic: "off" });
}));

test("before the guardian reports figures, nothing can be chosen and the panel says why", withDocument(async () => {
  const h = harness({ shrink: { ...SHRINK, takes_requests: false, note: "The Windows guardian in use has not reported shrink figures yet.",
    disks: [{ disk: "app", name: "Main disk", file_bytes: null, can_come_back_bytes: null, minutes: null, choosable: false,
      words: "How much can come back is not known yet. How long it takes is not known yet. Last time: Gave back 3.0 GB." }] } });
  await opened(h);
  const text = h.panel.element.textContent;
  assert.match(text, /has not reported shrink figures yet/);
  assert.match(text, /Last time: Gave back 3\.0 GB\./);
  assert.equal(tick(h.panel.element, "app").disabled, true);
  assert.equal(buttonNamed(h.panel.element, "Shrink at the next close").disabled, true);
  assert.equal(all(h.panel.element, (n) => n.dataset.field === "shrink_automatic")[0].disabled, true);
  const missing = harness({ shrink: { schema_version: 1, available: false, reason: "The Windows guardian's folder is not available in this session." } });
  await opened(missing);
  assert.match(missing.panel.element.textContent, /folder is not available in this session/);
}));

test("a cleanup that frees enough says so and opens the section from its link", withDocument(async () => {
  const applied = { run: 3, plan_id: "storage-plan-" + "a".repeat(32), review_sha256: "b".repeat(64), freed_bytes: 30 * GB, categories: {},
    freed_by_cleanups: { readable: true, freed_bytes: 30 * GB }, counter_problem: null, seconds: 1,
    give_back: { disk: "app", can_come_back_bytes: 28 * GB, minutes: 2, words: "About 28 GB can now be given back to Windows from the main disk. Expected time is about 2 minutes, including a one-time safety copy of the main disk, and it can take longer. Agent Rocko is closed meanwhile." } };
  const h = harness({ applied });
  await settle();
  const note = all(h.panel.element, (n) => n.dataset.giveBack === "true")[0];
  assert.match(note.textContent, /About 28 GB can now be given back to Windows from the main disk\. Expected time is about 2 minutes, including a one-time safety copy of the main disk, and it can take longer/);
  buttonNamed(h.panel.element, "Show how to give it back").listeners.click();
  const box = section(h.panel.element);
  assert.equal(box.open, true);
  box.listeners.toggle();
  await settle();
  assert.equal(tick(h.panel.element, "app").checked, true);
}));

test("the confirm rounds decimal GB half up", () => {
  const text = storageShrinkConfirmText([
    row("app", "Main disk", 10_500_000_000, 2),
    row("models", "Model disk", 1_050_000_000, 2)
  ], ["app", "models"]);
  assert.match(text, /Main disk: about 11 GB comes back/);
  assert.match(text, /Model disk: about 1\.1 GB comes back/);
});

test("the confirm never invents a time it does not know", () => {
  const text = storageShrinkConfirmText([{ disk: "models", name: "Model disk", can_come_back_bytes: null, minutes: null }], ["models"]);
  assert.match(text, /Model disk: how much comes back is not known yet, time not known yet\./);
  assert.match(text, /How long it takes in all is not known yet/);
  assert.doesNotMatch(text, /In all, about/);
});
