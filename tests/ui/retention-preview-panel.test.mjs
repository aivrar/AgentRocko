import assert from "node:assert/strict";
import test from "node:test";

import { createRetentionPreviewPanel, RETENTION_PREVIEW_MAX_POLLS } from "../../src/agent_rocko/ui/retention-preview-panel.js";
import { OperationsClient } from "../../src/agent_rocko/ui/operations-client.js";

class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this._text = ""; this.dataset = {}; this.listeners = {}; this.disabled = false; }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c?.textContent ?? String(c)).join(""); }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this._text = ""; this.children = [...c]; }
  addEventListener(name, f) { this.listeners[name] = f; }
  setAttribute() {}
}

function find(node, text) {
  if (node.tagName === "BUTTON" && node.textContent.includes(text)) return node;
  for (const child of node.children ?? []) { const hit = child?.children ? find(child, text) : null; if (hit) return hit; }
  return null;
}

const LAST = { schema_version: 1, status: "complete", incomplete_reasons: [], started_at_ms: 1794040000000, seconds: 96.4,
  mutates: false, orphans: { scope: "partial", count: 1079, bytes: 12582912, files: 900, rows: 179, unallocated_files: 0, by_day: {}, sample: [] },
  copies: [{ path: "backups/observability202-before.sqlite3", bytes: 945471488, modified_at_ms: 1789000000000, transaction: "observability202" }],
  copies_bytes: 945471488, copies_note: "AR does not open files with these names. Moving or deleting one is your decision.",
  not_read: [{ folder: "self-build", reason: "self-build source copies" }], never_read: [{ folder: "credentials", reason: "provider credentials" }],
  checked: { folders: ["harness"], databases: 40, bytes_read: 1 } };

async function settle() { for (let i = 0; i < 5; i += 1) await new Promise((r) => setImmediate(r)); }

test("the preview panel starts one background run, reads status while it runs, and shows the last result", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const calls = [], timers = [];
    let running = false;
    const client = { async retentionPreview({ start }) {
      calls.push(start);
      if (start) running = true;
      return { schema_version: 1, running, started_at_ms: running ? 1794040000000 : null, last: running ? null : LAST, error: null };
    } };
    const panel = createRetentionPreviewPanel({ client, setTimer: (f) => { timers.push(f); return timers.length; }, clearTimer: () => {} });
    await settle();
    assert.match(panel.element.textContent, /Read only: this shows what a cleanup could free, and nothing is moved or deleted/);
    assert.match(panel.element.textContent, /reads about 2 GB.*chats may be slower while it runs/s);
    assert.match(panel.element.textContent, /took 96 s · complete/);
    assert.match(panel.element.textContent, /1,079 saved evidence items \(12\.0 MiB\) are named by nothing that was read/);
    assert.match(panel.element.textContent, /observability202-before\.sqlite3 · 901\.7 MiB · modified .*made by observability202/s);
    assert.match(panel.element.textContent, /Moving or deleting one is your decision/);
    assert.match(panel.element.textContent, /An upper bound, not a delete list: 1 folders were not read \(self-build\)/);
    find(panel.element, "Preview cleanup").listeners.click();
    await settle();
    assert.deepEqual(calls, [false, true]);
    assert.match(panel.element.textContent, /Running since/);
    assert.equal(find(panel.element, "Preview running").disabled, true);
    assert.equal(timers.length, 1);
    running = false;
    timers.shift()();
    await settle();
    assert.deepEqual(calls, [false, true, false]);
    assert.equal(timers.length, 0);
    assert.match(panel.element.textContent, /complete/);
    panel.dispose();
  } finally {
    globalThis.document = previous;
  }
});

test("an incomplete preview shows its reasons and no totals; reads stop after the poll limit", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const incomplete = { ...LAST, status: "incomplete", orphans: null, incomplete_reasons: ["unregistered folder: new-store"] };
    let timers = 0;
    const client = { async retentionPreview() { return { schema_version: 1, running: true, started_at_ms: 1, last: incomplete, error: null }; } };
    const panel = createRetentionPreviewPanel({ client, setTimer: (f) => { timers += 1; setImmediate(f); return timers; }, clearTimer: () => {} });
    for (let i = 0; i < RETENTION_PREVIEW_MAX_POLLS + 20 && timers < RETENTION_PREVIEW_MAX_POLLS; i += 1) await settle();
    await settle();
    assert.equal(timers, RETENTION_PREVIEW_MAX_POLLS);
    assert.match(panel.element.textContent, /No totals, because the preview did not finish: unregistered folder: new-store/);
    assert.doesNotMatch(panel.element.textContent, /saved evidence items/);
    assert.match(panel.element.textContent, /Status is no longer refreshing/);
    panel.dispose();
  } finally {
    globalThis.document = previous;
  }
});

test("the client starts with an exact query and refuses a preview that claims totals it did not finish", async () => {
  const paths = [];
  let reply = { schema_version: 1, running: false, started_at_ms: null, last: LAST, error: null };
  const client = new OperationsClient({ async invoke(path) { paths.push(path); return reply; } });
  await client.retentionPreview();
  await client.retentionPreview({ start: true });
  assert.deepEqual(paths, ["/orchestrators?action=retention_preview", "/orchestrators?action=retention_preview&start=true"]);
  for (const bad of [{ ...LAST, status: "incomplete" }, { ...LAST, orphans: null }, { ...LAST, mutates: true },
    { ...LAST, started_at_ms: 2 ** 60 }]) {
    reply = { schema_version: 1, running: false, started_at_ms: null, last: bad, error: null };
    await assert.rejects(client.retentionPreview(), /Storage cleanup preview response is invalid/);
  }
  await assert.rejects(client.retentionPreview({ start: "yes" }), /start must be boolean/);
});

test("after a failed run the panel says the totals shown are the previous result", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const client = { async retentionPreview() {
      return { schema_version: 1, running: false, started_at_ms: null, last: LAST, error: "OSError", failed_at_ms: 1794040500000 };
    } };
    const panel = createRetentionPreviewPanel({ client, setTimer: () => 0, clearTimer: () => {} });
    await settle();
    assert.match(panel.element.textContent, /The latest preview failed \(OSError\) at .*The result below is the previous one, from /s);
    assert.match(panel.element.textContent, /Previous run .* took 96 s/);
    assert.doesNotMatch(panel.element.textContent, /Last run/);
    panel.dispose();
  } finally {
    globalThis.document = previous;
  }
});
