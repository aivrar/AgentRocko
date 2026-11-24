import assert from "node:assert/strict";
import test from "node:test";

import { createStoragePanel, storageAgoWords, storageConfirmText, storageLastRunWords, storageReasonWords } from "../../src/agent_rocko/ui/storage-panel.js";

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
  keep_settings: { readable: true }, freed_by_cleanups: { readable: true, freed_bytes: 0 }, categories: CATEGORIES, mutates: false };
const INVENTORY = { run: 1, categories: [
  { id: "media.image", title: "Generated images", cleanable: true, count: 5, bytes: 5 * 1024 ** 2, size_complete: true,
    would_free_count: 2, would_free_bytes: 2 * 1024 ** 2, protected: { owner_active: { count: 2, bytes: 2048 }, pinned: { count: 1, bytes: 1024 } } },
  { id: "cli-jobs", title: "CLI job copies and records", cleanable: false, count: 0, bytes: 3 * 1024 ** 3, size_complete: true,
    would_free_count: 0, would_free_bytes: 0, protected: {}, why_not_cleaned: "Not cleaned yet: an area holds run records.",
    measured: false, size_from: "last_measured", measured_at_ms: Date.now() - 20 * 60000, measuring: false }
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
  freed_by_cleanups: { readable: true, freed_bytes: 7 * 1024 ** 2 }, counter_problem: null, seconds: 1 };
const HARNESS = { harness: { saved: { revision: 4, settings: { keep_work_days: 14, log_history_days: 7 } } } };

function harness({ confirmAnswer = true, failWith = null, saveAnswer = {} } = {}) {
  const calls = [], timers = [], confirms = [];
  let status = { ...STATUS };
  const applicationClient = { async invoke(path, { body, readOnly }) {
    calls.push({ path, body, readOnly });
    if (path === "/models/fleet") {
      if (body.action === "endpoints.status") return structuredClone(HARNESS);
      return { schema_version: 1, saved: { revision: body.expected_revision + 1 }, ...saveAnswer };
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

test("categories the person chooses (chosen_only from the server) start unticked; the others start ticked",
  withDocument(async () => {
    CATEGORIES.push({ id: "cli-job-copies", title: "Working copies of ended CLI jobs", cleanable: true, chosen_only: true },
      { id: "vme-render-temporaries", title: "Kept files of ended video renders", cleanable: true, chosen_only: true },
      { id: "cli-job-cache", title: "Project clone caches (rebuilt when needed)", cleanable: true, chosen_only: false });
    try {
      const { panel } = harness();
      await settle();
      assert.equal(box(panel.element, "cli-job-copies").checked, false);
      assert.equal(box(panel.element, "vme-render-temporaries").checked, false);
      assert.equal(box(panel.element, "cli-job-cache").checked, true);
      assert.equal(box(panel.element, "test-leftovers").checked, true);
    } finally {
      CATEGORIES.splice(-3, 3);
    }
  }));

test("a short tick and row title keeps its longer note under the tick and under the row",
  withDocument(async () => {
    const about = "Only copies whose work is in the project or a saved patch. Their patches and records stay; files the project ignores, which no patch holds, go with the copy.";
    CATEGORIES.push({ id: "cli-job-copies", title: "Working copies of ended CLI jobs", cleanable: true, about });
    INVENTORY.categories.push({ id: "cli-job-copies", title: "Working copies of ended CLI jobs", cleanable: true, count: 1, bytes: 1024,
      size_complete: true, would_free_count: 1, would_free_bytes: 1024, protected: {}, about });
    try {
      const { panel, timers } = harness();
      await settle();
      const label = all(panel.element, (n) => n.tagName === "LABEL" && n.children.includes(box(panel.element, "cli-job-copies")))[0];
      assert.equal(label.textContent, " Working copies of ended CLI jobs");
      const notes = () => all(panel.element, (n) => n.tagName === "SMALL" && n.textContent === about).length;
      assert.equal(notes(), 1);
      buttonNamed(panel.element, "Check storage").listeners.click();
      await settle();
      await timers.shift()();
      await settle();
      assert.match(panel.element.textContent, /Working copies of ended CLI jobs: 1\.00 KiB \(1 item\)/);
      assert.equal(notes(), 2);
    } finally {
      CATEGORIES.pop();
      INVENTORY.categories.pop();
    }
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
    assert.match(text, /CLI job copies and records: 3\.00 GiB, measured 20 minutes ago.*Measured only\. Not cleaned yet: an area holds run records\./s);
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
    assert.match(text, /7\.00 MiB freed by cleanups so far\. This space is free inside Agent Rocko's disk file; the file itself has not been made smaller\./);
    assert.doesNotMatch(text, /shrunk|shrink/);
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
  // storage-keep: nothing saved means the default, 30 days; Forever saves 0.
  const forever = () => all(panel.element, (n) => n.tagName === "SELECT" && n.dataset.focusKey === "settings.system.storage.keep-media")[0];
  assert.equal(forever().value, "days");
  assert.match(panel.element.textContent, /30 unless you change it/);
  forever().value = "forever"; forever().listeners.change();
  assert.equal(forever().value, "forever");
  const work = all(panel.element, (n) => n.tagName === "INPUT" && n.dataset.field === "keep_work_days")[0];
  assert.equal(work.value, 14);
  work.value = "30"; work.listeners.change();
  buttonNamed(panel.element, "Save keep settings").listeners.click();
  await settle();
  const save = calls.find((c) => c.body.action === "endpoints.harness_save");
  assert.deepEqual(save.body, { action: "endpoints.harness_save", expected_revision: 4, command_id: "keep-1",
    settings: { keep_work_days: 30, log_history_days: 7, keep_media_days: 0 } });
  assert.match(panel.element.textContent, /Keep settings saved/);
}));

test("a saved media days value is shown as saved, and Forever as Forever", withDocument(async () => {
  for (const [saved, choice, shown] of [[90, "days", "90"], [0, "forever", ""]]) {
    const applicationClient = { async invoke(path, { body }) {
      if (path === "/models/fleet") return { harness: { saved: { revision: 1, settings: { keep_media_days: saved } } } };
      if (body.action === "status") return STATUS;
      throw new Error("unexpected");
    } };
    const panel = createStoragePanel({ applicationClient, confirm: () => true, setTimer: () => 1, clearTimer: () => {} });
    await settle();
    const select = all(panel.element, (n) => n.tagName === "SELECT" && n.dataset.focusKey === "settings.system.storage.keep-media")[0];
    assert.equal(select.value, choice);
    const days = all(panel.element, (n) => n.tagName === "INPUT" && n.type === "number" && !n.dataset.field)[0];
    assert.equal(days.value, shown);
  }
}));

test("a keep settings save names the fields that wait for a restart, and only those", withDocument(async () => {
  // The owner (2026-11-24): saved settings apply now; the server's restart_fields names any that wait.
  for (const [answer, words] of [[{ restart_fields: [] }, null], [{}, null],
                                 [{ restart_fields: ["old_engine_copies"] }, "These wait for a restart: old_engine_copies."]]) {
    const { panel } = harness({ saveAnswer: answer });
    await settle();
    buttonNamed(panel.element, "Save keep settings").listeners.click();
    await settle();
    assert.match(panel.element.textContent, /Keep settings saved\. The next check and preview use them\./);
    if (words) assert.ok(panel.element.textContent.includes(words));
    else assert.doesNotMatch(panel.element.textContent, /wait for a restart/);
  }
}));

test("reason words are plain, and an unknown word still reads", () => {
  assert.equal(storageReasonWords("owner_unknown"), "its job's state is not known");
  assert.equal(storageReasonWords("some_new_reason"), "some new reason");
  // F10: why a render's kept files stay.
  assert.equal(storageReasonWords("can_still_be_recovered"), "can still be recovered");
  assert.equal(storageReasonWords("render_running"), "its render is still running");
  assert.match(storageReasonWords("owner_unreadable"), /^owner unreadable \(/);
  // Why a CLI job's working copy is kept (storage_cleanup._job_copy_verdicts), never a raw code.
  for (const word of ["job_not_ended", "no_end_time", "capture_not_finished", "read_by_next_review", "work_not_saved",
    "named_twice", "not_in_job_record", "job_record_unreadable"]) {
    assert.notEqual(storageReasonWords(word), word.replaceAll("_", " "), word);
  }
  assert.equal(storageReasonWords("work_not_saved"), "its work is not saved in the project or a patch");
  assert.doesNotMatch(storageConfirmText({ ...PLAN, includes_imported: false, summary: { "media.image": PLAN.summary["media.image"] } }), /uploaded/);
});

test("the final confirm before Clean now keeps a category's note: ignored files go with a job copy", () => {
  const about = "Only copies whose work is in the project or a saved patch. Their patches and records stay; files the project ignores, which no patch holds, go with the copy.";
  const text = storageConfirmText({ ...PLAN, includes_imported: false, total_count: 1, total_bytes: 1024,
    summary: { "cli-job-copies": { count: 1, bytes: 1024, title: "Working copies of ended CLI jobs", about } } });
  assert.match(text, /^Working copies of ended CLI jobs: 1 item, 1\.00 KiB \(Only copies .*files the project ignores, which no patch holds, go with the copy\)$/m);
  assert.doesNotMatch(storageConfirmText(PLAN), /\(Only/);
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

// --- round 4 -----------------------------------------------------------------------------------------------------------

test("each tick is inside its own label, so the row text names and toggles it", withDocument(async () => {
  const { panel } = harness();
  await settle();
  for (const category of ["media.image", "media.imported", "test-leftovers"]) {
    const input = box(panel.element, category);
    const label = all(panel.element, (n) => n.tagName === "LABEL" && n.children.includes(input))[0];
    assert.ok(label, `${category} has a label around it`);
    assert.match(label.textContent, category === "media.imported" ? /Your own uploaded files/ : /\S/);
  }
}));

test("the last cleanup's account is shown when the panel opens, also when it was cut short", withDocument(async () => {
  const now = Date.now();
  const lastRun = { readable: true, schema_version: 1, state: "ended", requested_by: "keeper", started_at_ms: now - 3 * 3600000,
    finished_at_ms: now - 3 * 3600000, freed_bytes: 8192, cut_short: true, cut_reason: "ar_stopped",
    by_category: { "test-leftovers": { title: "Test leftovers", deleted: 1, freed_bytes: 8192, kept: { recently_changed: 2 }, failed: {}, not_done: 0 } },
    disk_low_words: "disk low, keep settings freed 8.0 KB; still below the least free space" };
  const keeper = { enabled: true, running: false, last_look: "ran", next_pass_at_ms: now + 3600000, last_pass: lastRun,
    what_it_does: "Once a day while Agent Rocko is idle, it cleans by the keep settings." };
  const applicationClient = { async invoke(path, { body }) {
    if (path === "/models/fleet") return structuredClone(HARNESS);
    if (body.action === "status") return { ...STATUS, last_run: lastRun, keeper };
    throw new Error("unexpected");
  } };
  const panel = createStoragePanel({ applicationClient, confirm: () => true, setTimer: () => 1, clearTimer: () => {} });
  await settle();
  const text = panel.element.textContent;
  assert.match(text, /Last cleanup by the automatic cleanup, 3 hours ago: 8\.00 KiB freed\./);
  assert.match(text, /Test leftovers: 1 item removed, 8\.00 KiB; kept: changed recently: 2 items\./);
  assert.match(text, /The disk was low: disk low, keep settings freed 8\.0 KB; still below the least free space\./);
  assert.match(text, /It was cut short: Agent Rocko stopped before it could finish\./);
  assert.match(text, /Once a day while Agent Rocko is idle/);
  assert.match(text, /It last ran 3 hours ago and freed 8\.00 KiB \(cut short: Agent Rocko stopped before it could finish\)\./);
  assert.match(text, /also on the Connections page/);
  assert.deepEqual(storageLastRunWords({ state: "ended", requested_by: "page", finished_at_ms: now, freed_bytes: 0, by_category: {}, cut_short: true, cut_reason: "error:OSError" }, now),
    ["Last cleanup from this page, just now: 0 B freed.", "It was cut short: an error (OSError)."]);
  assert.equal(storageAgoWords(now - 60000, now), "1 minute ago");
  assert.equal(storageAgoWords(now - 3 * 86400000, now), "3 days ago");
}));

test("the automatic cleanup switch saves storage_keeper false, and on again removes it", withDocument(async () => {
  const { panel, calls } = harness();
  await settle();
  const toggle = all(panel.element, (n) => n.tagName === "INPUT" && n.dataset.field === "storage_keeper")[0];
  assert.equal(toggle.checked, true);
  assert.ok(all(panel.element, (n) => n.tagName === "LABEL" && n.children.includes(toggle))[0]);
  toggle.checked = false; toggle.listeners.change();
  buttonNamed(panel.element, "Save keep settings").listeners.click();
  await settle();
  const save = calls.find((c) => c.body.action === "endpoints.harness_save");
  assert.equal(save.body.settings.storage_keeper, false);
}));

test("measured-only folders being measured are read again until their new size is known", withDocument(async () => {
  const timers = [], calls = [];
  const measuring = { ...INVENTORY, run: 1, categories: INVENTORY.categories.map((row) => row.cleanable ? row
    : { ...row, bytes: null, size_complete: false, size_from: "not_measured_yet", measured_at_ms: undefined, measuring: true }) };
  let status = { ...STATUS };
  const applicationClient = { async invoke(path, { body }) {
    calls.push(body);
    if (path === "/models/fleet") return structuredClone(HARNESS);
    if (body.action === "inventory") return { schema_version: 1, action: "inventory", run: 1, running: false, result: measuring };
    return status;
  } };
  const panel = createStoragePanel({ applicationClient, confirm: () => true,
    setTimer: (f) => { timers.push(f); return timers.length; }, clearTimer: () => {} });
  await settle();
  buttonNamed(panel.element, "Check storage").listeners.click();
  await settle();
  assert.match(panel.element.textContent, /CLI job copies and records: measuring…/);
  assert.equal(timers.length, 1);
  status = { ...STATUS, folder_sizes: { measuring: false, folders: { "cli-jobs": { bytes: 2 * 1024 ** 3, complete: false, measured_at_ms: Date.now() } } } };
  await timers.shift()();
  await settle();
  assert.match(panel.element.textContent, /CLI job copies and records: at least 2\.00 GiB, measured just now/);
  assert.equal(timers.length, 0, "no more reads once the measure is done");
  buttonNamed(panel.element, "Measure these folders again").listeners.click();
  await settle();
  assert.deepEqual(calls.filter((c) => c.action === "inventory").at(-1), { action: "inventory", refresh_sizes: true });
}));

test("an automatic cleanup going on when the panel opens is followed until the server says it ended", withDocument(async () => {
  const timers = [];
  let answer = { ...STATUS, running: { action: "keeper", started_at_ms: 1, run: 9 } };
  const applicationClient = { async invoke(path) {
    if (path === "/models/fleet") return structuredClone(HARNESS);
    return answer;
  } };
  const panel = createStoragePanel({ applicationClient, confirm: () => true,
    setTimer: (f) => { timers.push(f); return timers.length; }, clearTimer: () => {} });
  await settle();
  assert.equal(buttonNamed(panel.element, "Check storage").disabled, true);
  answer = { ...STATUS, running: null };
  await timers.shift()();
  await settle();
  assert.equal(buttonNamed(panel.element, "Check storage").disabled, false);
}));

test("an odd last-run record or keeper record never stops the panel from showing its status", withDocument(async () => {
  const odd = { readable: true, schema_version: 1, state: "ended", finished_at_ms: "soon", freed_bytes: "lots",
    by_category: { x: null, y: { deleted: "a", kept: 3 }, z: { title: "Test leftovers", deleted: 1, freed_bytes: 10 } }, cut_short: true, cut_reason: 7 };
  assert.deepEqual(storageLastRunWords(odd, Date.now()), ["Last cleanup, at an unknown time: unknown size freed.",
    "Test leftovers: 1 item removed, 10 B.", "It was cut short: for a reason not recorded."]);
  assert.deepEqual(storageLastRunWords([1, 2]), []);
  const applicationClient = { async invoke(path, { body }) {
    if (path === "/models/fleet") return structuredClone(HARNESS);
    if (body.action === "status") return { ...STATUS, last_run: odd, keeper: { enabled: true, last_pass: { state: "ended", by_category: { x: null } }, what_it_does: 5 } };
    throw new Error("unexpected");
  } };
  const panel = createStoragePanel({ applicationClient, confirm: () => true, setTimer: () => 1, clearTimer: () => {} });
  await settle();
  assert.match(panel.element.textContent, /Test leftovers: 1 item removed/);
  assert.equal(buttonNamed(panel.element, "Preview").disabled, false, "the status was read and drawn");
}));
