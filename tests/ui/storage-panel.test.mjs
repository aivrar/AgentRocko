import assert from "node:assert/strict";
import test from "node:test";

import { createStoragePanel, storageConfirmText, storageReasonWords } from "../../src/agent_rocko/ui/storage-panel.js";

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this._text = ""; this.dataset = {}; this.listeners = {};
    this.disabled = false; this.hidden = false; this.checked = false; this.value = ""; this.className = "";
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c?.textContent ?? String(c)).join(""); }
  append(...c) { this.children.push(...c); }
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
const box = (root, id) => all(root, (n) => n.tagName === "INPUT" && n.dataset.category === id)[0];

async function settle() { for (let i = 0; i < 8; i += 1) await new Promise((r) => setImmediate(r)); }

const CATEGORIES = [
  { id: "media.image", title: "Generated images", cleanable: true },
  { id: "media.imported", title: "Your uploads and imports (removed only when you ask)", cleanable: true },
  { id: "test-leftovers", title: "Left by tests; no shipped code writes them", cleanable: true },
  { id: "cli-jobs", title: "CLI job copies and records", cleanable: false, why_not_cleaned: "Not cleaned yet: an area holds run records." }
];
const STATUS = { schema_version: 1, running: null, last_inventory: null, last_plan: null, last_apply: null, last_error: null,
  keep_settings: { readable: true }, freed_since_shrink: { readable: true, freed_bytes: 0 }, categories: CATEGORIES, mutates: false };
const INVENTORY = { run: 1, categories: [
  { id: "media.image", title: "Generated images", cleanable: true, count: 5, bytes: 5 * 1024 ** 2, size_complete: true,
    would_free_count: 2, would_free_bytes: 2 * 1024 ** 2, protected: { owner_active: { count: 2, bytes: 2048 }, pinned: { count: 1, bytes: 1024 } } },
  { id: "cli-jobs", title: "CLI job copies and records", cleanable: false, count: 0, bytes: 3 * 1024 ** 3, size_complete: true,
    would_free_count: 0, would_free_bytes: 0, protected: {}, why_not_cleaned: "Not cleaned yet: an area holds run records." }
], complete: true, free_bytes: 50 * 1024 ** 3, no_generation_record: { count: 0, bytes: 0, why: "" }, settings: { readable: true } };
const PLAN = { run: 2, plan_id: "storage-plan-" + "a".repeat(32), review_sha256: "b".repeat(64), created_at_ms: 1, expires_at_ms: 3600001,
  categories: ["media.image", "media.imported"], limits: { older_than_days: 0 },
  summary: { "media.image": { count: 2, bytes: 2 * 1024 ** 2, title: "Generated images" },
    "media.imported": { count: 1, bytes: 1024 ** 2, title: "Your uploads and imports (removed only when you ask)" } },
  total_count: 3, total_bytes: 3 * 1024 ** 2, truncated: false, not_cleanable: {}, settings_unreadable: false, includes_imported: true,
  rows: [{ id: "media.image", title: "Generated images", protected: { curated: { count: 1, bytes: 10 } } },
    { id: "media.imported", title: "Your uploads and imports (removed only when you ask)", protected: {} }] };
const APPLIED = { run: 3, plan_id: PLAN.plan_id, review_sha256: PLAN.review_sha256, freed_bytes: 2 * 1024 ** 2,
  categories: { "media.image": { title: "Generated images", deleted: 2, freed_bytes: 2 * 1024 ** 2, kept: {}, failed: {}, not_done: 0 },
    "media.imported": { title: "Your uploads and imports (removed only when you ask)", deleted: 0, freed_bytes: 0, kept: { referenced: 1 }, failed: {}, not_done: 0 } },
  freed_since_shrink: { readable: true, freed_bytes: 7 * 1024 ** 2 }, counter_problem: null, seconds: 1 };
const HARNESS = { harness: { saved: { revision: 4, settings: { keep_work_days: 14, log_history_days: 7 } } } };

function harness({ confirmAnswer = true, failWith = null } = {}) {
  const calls = [], timers = [], confirms = [];
  let status = { ...STATUS };
  const applicationClient = { async invoke(path, { body, readOnly }) {
    calls.push({ path, body, readOnly });
    if (path === "/models/fleet") {
      if (body.action === "endpoints.status") return structuredClone(HARNESS);
      return { schema_version: 1, saved: { revision: body.expected_revision + 1 } };
    }
    if (failWith && body.action === failWith.action) throw Object.assign(new Error(failWith.message), { code: failWith.code });
    if (body.action === "status") return status;
    if (body.action === "inventory") { status = { ...status, last_inventory: INVENTORY }; return { schema_version: 1, action: "inventory", run: 1, running: true }; }
    if (body.action === "plan") return { schema_version: 1, action: "plan", run: 2, running: false, result: PLAN };
    if (body.action === "apply") return { schema_version: 1, action: "apply", run: 3, running: false, result: APPLIED };
    throw new Error("unexpected");
  } };
  const panel = createStoragePanel({ applicationClient, confirm: (text) => { confirms.push(text); return confirmAnswer; },
    setTimer: (f) => { timers.push(f); return timers.length; }, clearTimer: () => {}, makeId: () => "keep-1" });
  return { panel, calls, timers, confirms };
}

function withDocument(run) {
  return async () => {
    const previous = globalThis.document;
    globalThis.document = { createElement: (tag) => new Node(tag) };
    try { await run(); } finally { globalThis.document = previous; }
  };
}

test("ticks: the person's own uploads start unticked and say so; measured-only areas are not offered",
  withDocument(async () => {
    const { panel } = harness();
    await settle();
    const text = panel.element.textContent;
    assert.match(text, /Your own uploads are never cleaned unless you tick them/);
    assert.equal(box(panel.element, "media.image").checked, true);
    assert.equal(box(panel.element, "media.imported").checked, false);
    assert.match(text, /Your own uploaded files \(uploads and imports\)/);
    assert.equal(box(panel.element, "cli-jobs"), undefined);
    assert.equal(buttonNamed(panel.element, "Clean now").hidden, true);
  }));

test("check storage runs in the background and shows sizes, what could go, and why the rest is kept",
  withDocument(async () => {
    const { panel, calls, timers } = harness();
    await settle();
    buttonNamed(panel.element, "Check storage").listeners.click();
    await settle();
    assert.equal(buttonNamed(panel.element, "Check storage").disabled, true);
    assert.equal(timers.length, 1);
    await timers.shift()();
    await settle();
    const text = panel.element.textContent;
    assert.match(text, /Generated images: 5\.00 MiB \(5 items\)/);
    assert.match(text, /Your keep settings would free 2 items \(2\.00 MiB\)/);
    assert.match(text, /Kept: its job is still running or can still resume: 2 items \(2\.00 KiB\); pinned: 1 item \(1\.00 KiB\)/);
    assert.match(text, /CLI job copies and records: 3\.00 GiB.*Measured only\. Not cleaned yet: an area holds run records\./s);
    assert.match(text, /Free on this disk: 50\.0 GiB/);
    assert.deepEqual(calls.filter((c) => c.path === "/storage/actions").map((c) => [c.body.action, c.readOnly]),
      [["status", true], ["inventory", true], ["status", true]]);
    assert.equal(buttonNamed(panel.element, "Check storage").disabled, false);
  }));

test("preview, then clean now applies that exact plan after a confirm that repeats its numbers",
  withDocument(async () => {
    const { panel, calls, confirms } = harness();
    await settle();
    const imported = box(panel.element, "media.imported");
    imported.checked = true; imported.listeners.change();
    const mode = all(panel.element, (n) => n.tagName === "SELECT" && n.dataset.focusKey === "settings.system.storage.mode")[0];
    mode.value = "everything"; mode.listeners.change();
    buttonNamed(panel.element, "Preview").listeners.click();
    await settle();
    const planCall = calls.find((c) => c.body.action === "plan");
    assert.deepEqual(planCall.body, { action: "plan", categories: ["media.image", "media.imported", "test-leftovers"], limits: { older_than_days: 0 } });
    assert.match(panel.element.textContent, /Preview: 3 items, 3\.00 MiB/);
    assert.match(panel.element.textContent, /This includes your own uploaded files\./);
    assert.match(panel.element.textContent, /kept: organised in your library: 1 item/);
    buttonNamed(panel.element, "Clean now").listeners.click();
    await settle();
    assert.equal(confirms.length, 1);
    assert.match(confirms[0], /Clean now removes 3 items \(3\.00 MiB\):\nGenerated images: 2 items, 2\.00 MiB\nYour uploads and imports.*: 1 item, 1\.00 MiB\nThis includes your own uploaded files\./);
    const applyCall = calls.find((c) => c.body.action === "apply");
    assert.deepEqual(applyCall.body, { action: "apply", plan_id: PLAN.plan_id, review_sha256: PLAN.review_sha256 });
    assert.equal(applyCall.readOnly, false);
    const text = panel.element.textContent;
    assert.match(text, /Cleaned: 2\.00 MiB freed\./);
    assert.match(text, /Generated images: 2 items removed, 2\.00 MiB freed/);
    assert.match(text, /kept: still used somewhere: 1 item/);
    assert.match(text, /7\.00 MiB freed since the disk file was last shrunk\./);
    assert.doesNotMatch(text, /shrink(s|ing) (it )?automatically/);
  }));

test("a declined confirm cleans nothing", withDocument(async () => {
  const { panel, calls } = harness({ confirmAnswer: false });
  await settle();
  buttonNamed(panel.element, "Preview").listeners.click();
  await settle();
  buttonNamed(panel.element, "Clean now").listeners.click();
  await settle();
  assert.equal(calls.some((c) => c.body.action === "apply"), false);
  assert.match(panel.element.textContent, /Nothing was cleaned\./);
}));

test("busy and failed runs are said plainly and the buttons come back", withDocument(async () => {
  const busy = harness({ failWith: { action: "plan", code: "storage.busy", message: "A storage inventory is running; wait for it to finish (read status), then ask again." } });
  await settle();
  buttonNamed(busy.panel.element, "Preview").listeners.click();
  await settle();
  assert.match(busy.panel.element.textContent, /A storage inventory is running; wait for it to finish/);
  assert.equal(buttonNamed(busy.panel.element, "Preview").disabled, false);
  const broken = harness({ failWith: { action: "status", code: "capability.unavailable", message: "Storage cleanup could not be prepared at start (ValueError: x)" } });
  await settle();
  assert.match(broken.panel.element.textContent, /could not be prepared at start/);
  assert.equal(buttonNamed(broken.panel.element, "Preview").disabled, true);
}));

test("keep settings save through the harness settings save with the saved revision", withDocument(async () => {
  const { panel, calls } = harness();
  await settle();
  const forever = all(panel.element, (n) => n.tagName === "SELECT" && n.dataset.focusKey === "settings.system.storage.keep-media")[0];
  assert.equal(forever.value, "forever");
  forever.value = "days"; forever.listeners.change();
  const work = all(panel.element, (n) => n.tagName === "INPUT" && n.dataset.field === "keep_work_days")[0];
  assert.equal(work.value, 14);
  work.value = "30"; work.listeners.change();
  buttonNamed(panel.element, "Save keep settings").listeners.click();
  await settle();
  const save = calls.find((c) => c.body.action === "endpoints.harness_save");
  assert.deepEqual(save.body, { action: "endpoints.harness_save", expected_revision: 4, command_id: "keep-1",
    settings: { keep_work_days: 30, log_history_days: 7, keep_media_days: 30 } });
  assert.match(panel.element.textContent, /Keep settings saved/);
}));

test("reason words are plain, and an unknown word still reads", () => {
  assert.equal(storageReasonWords("owner_unknown"), "its job's state is not known");
  assert.equal(storageReasonWords("some_new_reason"), "some new reason");
  assert.doesNotMatch(storageConfirmText({ ...PLAN, includes_imported: false, summary: { "media.image": PLAN.summary["media.image"] } }), /uploaded/);
});

test("a run already going when the panel opens is followed until it ends, and unmounting stops that", withDocument(async () => {
  const timers = [], cleared = [];
  let answer = { ...STATUS, running: { action: "inventory", started_at_ms: 1, run: 5 } };
  const calls = [];
  const applicationClient = { async invoke(path, { body }) {
    calls.push(body.action);
    if (path === "/models/fleet") return structuredClone(HARNESS);
    return answer;
  } };
  const open = () => createStoragePanel({ applicationClient, confirm: () => true,
    setTimer: (f) => { timers.push(f); return timers.length; }, clearTimer: (id) => cleared.push(id) });
  const panel = open();
  await settle();
  assert.match(panel.element.textContent, /A storage inventory is going on; this page follows it\./);
  assert.equal(buttonNamed(panel.element, "Check storage").disabled, true);
  assert.equal(buttonNamed(panel.element, "Preview").disabled, true);
  assert.equal(timers.length, 1);
  answer = { ...STATUS, running: null, last_inventory: { ...INVENTORY, run: 5 } };
  await timers.shift()();
  await settle();
  assert.equal(buttonNamed(panel.element, "Check storage").disabled, false);
  assert.equal(buttonNamed(panel.element, "Preview").disabled, false);
  assert.match(panel.element.textContent, /Generated images: 5\.00 MiB/);
  assert.equal(timers.length, 0);

  answer = { ...STATUS, running: { action: "apply", started_at_ms: 1, run: 6 } };
  const second = open();
  await settle();
  assert.equal(timers.length, 1);
  second.dispose();
  assert.equal(cleared.length, 1);
  const before = calls.length;
  await timers.shift()();
  await settle();
  assert.equal(calls.length, before, "an unmounted panel reads nothing more");
}));
