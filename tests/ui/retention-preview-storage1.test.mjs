import assert from "node:assert/strict";
import test from "node:test";

import { createRetentionPreviewPanel } from "../../src/agent_rocko/ui/retention-preview-panel.js";
import { OperationsClient } from "../../src/agent_rocko/ui/operations-client.js";

// storage1: the panel shows every place in plain words, what is not recognised with its size, and test leftovers.
class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this._text = ""; this.dataset = {}; this.listeners = {}; this.disabled = false; }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c?.textContent ?? String(c)).join(""); }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this._text = ""; this.children = [...c]; }
  addEventListener(name, f) { this.listeners[name] = f; }
  setAttribute() {}
}

const LAST = { schema_version: 1, status: "complete", incomplete_reasons: [], started_at_ms: 1794040000000, seconds: 300.2,
  mutates: false, orphans: { scope: "partial", count: 2, bytes: 2048, files: 2, rows: 0, unallocated_files: 0, by_day: {}, sample: [] },
  copies: [], copies_bytes: 0, copies_note: "AR does not open files with these names.",
  not_read: [{ folder: "cli-jobs", reason: "CLI agents' job copies and records" }], never_read: [],
  checked: { folders: ["harness"], databases: 1, bytes_read: 1 },
  folders: [{ name: "cli-jobs", read: "not read", what: "CLI agents' job copies of projects", trims: "nothing trims the copies" }],
  not_recognised: [
    { name: "mystery", kind: "folder", what: "not recognised: no code of this AR version is known to write it; not opened", bytes: 3 * 1024 ** 2, size_complete: false },
    { name: "far-away", kind: "folder", what: "not recognised; another volume", bytes: null, size_complete: false },
  ],
  leftovers: [{ name: "fence-probe-0123", what: "left by an old run of the live-state fence test", bytes: 0, size_complete: true }],
  loose_files: [{ name: "model-storage.json", what: "which models disk this installation uses", bytes: 180 }] };

async function settle() { for (let i = 0; i < 5; i += 1) await new Promise((r) => setImmediate(r)); }

test("the panel lists places in plain words, what is not recognised with its size, and test leftovers", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const client = { async retentionPreview() { return { schema_version: 1, running: false, started_at_ms: null, last: LAST, error: null }; } };
    const panel = createRetentionPreviewPanel({ client, setTimer: () => 0, clearTimer: () => {} });
    await settle();
    const text = panel.element.textContent;
    assert.match(text, /2 saved evidence items \(2\.00 KiB\)/);
    assert.match(text, /3 folders were not read \(cli-jobs, mystery, far-away\)/);
    assert.match(text, /2 not recognised · never opened/);
    assert.match(text, /mystery \(folder\) · at least 3\.00 MiB · not recognised: no code/);
    assert.match(text, /far-away \(folder\) · size not measured · not recognised; another volume/);
    assert.match(text, /1 left by old test runs/);
    assert.match(text, /fence-probe-0123 · 0 B · left by an old run of the live-state fence test/);
    assert.match(text, /What each folder is/);
    assert.match(text, /cli-jobs: CLI agents' job copies of projects · not read · trimmed by: nothing trims the copies/);
    assert.match(text, /model-storage\.json \(file, 180 B\): which models disk this installation uses/);
    panel.dispose();
  } finally {
    globalThis.document = previous;
  }
});

test("an older result without the place lists still draws", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const { folders, not_recognised, leftovers, loose_files, ...older } = LAST;
    const client = { async retentionPreview() { return { schema_version: 1, running: false, started_at_ms: null, last: older, error: null }; } };
    const panel = createRetentionPreviewPanel({ client, setTimer: () => 0, clearTimer: () => {} });
    await settle();
    assert.match(panel.element.textContent, /1 folders were not read \(cli-jobs\)/);
    assert.doesNotMatch(panel.element.textContent, /not recognised|What each folder is/);
    panel.dispose();
  } finally {
    globalThis.document = previous;
  }
});

test("the client accepts the place lists and refuses a row without a name", async () => {
  let reply = { schema_version: 1, running: false, started_at_ms: null, last: LAST, error: null };
  const client = new OperationsClient({ async invoke() { return reply; } });
  assert.equal((await client.retentionPreview()).last.not_recognised.length, 2);
  reply = { ...reply, last: { ...LAST, not_recognised: [{ kind: "folder", what: "x" }] } };
  await assert.rejects(client.retentionPreview(), /Storage cleanup preview response is invalid/);
});
