import assert from "node:assert/strict";
import test from "node:test";
import { webcrypto } from "node:crypto";
import { createCapsuleMemoryPanel } from "../../src/agent_rocko/ui/capsule-memory-panel.js";
if (!globalThis.crypto) globalThis.crypto = webcrypto;

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}
function find(root, predicate) {
  if (predicate(root)) return root;
  for (const child of root.children) { const result = find(child, predicate); if (result) return result; }
  return null;
}
const button = (root, text) => find(root, (node) => node.tag === "button" && node.textContent === text);
const field = (root, text) => find(root, (node) => node.attributes["aria-label"] === text);
const flush = () => new Promise((resolve) => setImmediate(resolve));

test('automatic archival exposes limits and preserves one exact uncertain policy change', async () => {
  const writes = [], hash = 'a'.repeat(64);
  const initial = { enabled: false, attention: 'expired', max_confidence: null, interval_seconds: 3600, batch_size: 4 };
  let current = { schema_version: 1, capsule_id: 'rocko', revision: 0, record: null, policy: initial,
    next_due_ms: null, last_run: null, runs: [], next_before_sequence: null, automatic_deletion: false };
  await setup(async (_path, options) => {
    if (options.method !== 'POST') return structuredClone(current);
    writes.push(structuredClone(options.body));
    if (writes.length === 1) throw new Error('Reply interrupted');
    const policy = { max_confidence: null, ...options.body.policy };
    const record = { capsule_id: 'rocko', revision: 1, sha256: hash, policy };
    current = { ...current, revision: 1, record, policy, next_due_ms: 123456 };
    return { record, replayed: true };
  }, async (panel, root) => {
    button(root, 'Load policy').listeners.click(); await flush();
    assert.equal(panel.hasPendingChanges(), false);
    field(root, 'Enable scheduled archival').checked = true;
    field(root, 'Enable scheduled archival').listeners.change();
    edit(root, 'Interval (seconds)', '60'); edit(root, 'Notes per pass', '2');
    assert.equal(panel.hasPendingChanges(), true, 'Unsaved policy changes block scope replacement');
    button(root, 'Save policy').listeners.click(); await flush();
    assert.match(root.textContent, /Reply interrupted/);
    assert.equal(panel.hasPendingChanges(), true, 'An uncertain write must retain its exact scope');
    assert.equal(button(root, 'Reload policy').disabled, true);
    button(root, 'Retry same policy').listeners.click(); await flush();
    assert.deepEqual(writes[0], writes[1]);
    assert.deepEqual(writes[0].policy, { enabled: true, attention: 'expired', interval_seconds: 60, batch_size: 2 });
    assert.match(root.textContent, /Automatic archival enabled/);
    assert.equal(panel.hasPendingChanges(), false);
    panel.setCapsule('other'); assert.equal(button(root, 'Reload policy'), null);
  });
});

test("usage pages preserve drafts, count accepted inputs and reset on agent change", async () => {
  const calls = [];
  await setup(async (path) => {
    const params = new URL(path, "http://localhost").searchParams; calls.push(params);
    if (params.get("action") === "memory_search") return page({ hits: [{ ...item(), excerpt: "Note" }],
      capacity: { bytes: 1048576, records: 4, revisions: 8, max_bytes: 16777216, max_records: 4096, max_revisions: 32768 } });
    if (params.get("action") === "memory_get") return item();
    const more = params.get("after_sequence") === "12";
    return { schema_version: 1, capsule_id: "rocko", memory_id: "note", instruction_authority: false,
      scope: "this_agent_accepted_inputs", accepted_inputs_scanned: 2, captures_in_page: 1,
      next_cursor: more ? null : { after_stream_id: "session/one", after_sequence: 12 }, history_complete: more,
      evidence: [{ stream_id: "session/one", event_id: more ? "accepted2" : "accepted1", sequence: more ? 15 : 12,
        revision: 1, sha256: "a".repeat(64), event_hash: "b".repeat(64), accepted_at_ms: 100, kind: "chat" }] };
  }, async (panel, root) => {
    button(root, "Search notes").listeners.click(); await flush();
    assert.match(root.textContent, /Memory storage · 6.3% used/);
    assert.match(root.textContent, /Shared app capacity/);
    button(root, "Open note").listeners.click(); await flush();
    edit(root, "Note content", "Unsaved portable draft");
    button(root, "Check usage").listeners.click(); await flush();
    assert.match(root.textContent, /1 capture in 2 accepted inputs checked · Partial history/);
    button(root, "Check more history").listeners.click(); await flush();
    assert.match(root.textContent, /2 captures in 4 accepted inputs checked · End of retained history/);
    assert.equal(field(root, "Note content").value, "Unsaved portable draft");
    assert.equal(calls.at(-1).get("after_stream_id"), "session/one");
    panel.setCapsule("other"); assert.equal(button(root, "Refresh usage"), null);
  });
});

test("cleanup preview requires explicit policy and uncertain retry retains exact batch", async () => {
  const writes = [];
  await setup(async (path, options) => {
    if (options.method !== "POST") return { schema_version: 1, capsule_id: "rocko", instruction_authority: false,
      automatic_deletion: false, policy: { attention: "invalidated" }, locked_in_page: 1, next_after_id: null,
      candidates: [{ memory_id: "note", revision: 2, sha256: "a".repeat(64), title: "Obsolete note" }] };
    writes.push(options.body);
    if (writes.length === 1) throw new Error("Connection lost; retry same batch");
    return { schema_version: 1, capsule_id: "rocko", instruction_authority: false, automatic_deletion: false,
      replayed: true, records: [{ memory_id: "note", revision: 3, sha256: "b".repeat(64), archived: true }] };
  }, async (_panel, root) => {
    assert.equal(button(root, "Preview policy cleanup").disabled, true);
    const review = field(root, "Review filter"); review.value = "invalidated"; review.listeners.change();
    button(root, "Preview policy cleanup").listeners.click(); await flush();
    assert.match(root.textContent, /1 candidate · 1 locked excluded/);
    assert.equal(writes.length, 0);
    button(root, "Archive 1 note").listeners.click(); await flush();
    assert.match(root.textContent, /Connection lost/);
    button(root, "Retry same batch").listeners.click(); await flush();
    assert.deepEqual(writes[0], writes[1]);
    assert.equal(writes[0].action, "memory_cleanup");
    assert.match(root.textContent, /Previous completion confirmed/);
    assert.equal(button(root, "Retry same batch"), null);
  });
});
const item = (overrides = {}) => ({ schema_version: 1, instruction_authority: false, capsule_id: "rocko", memory_id: "note",
  revision: 2, title: "Saved title", content: "Saved content", kind: "knowledge", tags: [], source: "", outcome: "unknown", archived: false, ...overrides });
const page = (overrides = {}) => ({ schema_version: 1, instruction_authority: false, capsule_id: "rocko", hits: [], next_after_id: null, ...overrides });
async function setup(invoke, run) {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  const panel = createCapsuleMemoryPanel({ applicationClient: { invoke }, capsuleId: "rocko" });
  try { await run(panel, panel.element); }
  finally { panel.dispose(); globalThis.document = previous; }
}
function edit(root, label, value) { const node = field(root, label); node.value = value; node.listeners.input(); }

test('episode controls validate metadata and preserve one uncertain save, recent order is explicit', async () => {
  const writes = [], reads = [];
  await setup(async (path, options) => {
    if (options.method !== 'POST') {
      reads.push(new URL(path, 'http://localhost').searchParams);
      return page({ truncated: true });
    }
    writes.push(options.body);
    if (writes.length === 1) throw new Error('Connection lost');
    return { record: item({ ...options.body, schema_version: 5, revision: 1 }), replayed: true };
  }, async (_panel, root) => {
    const order = field(root, 'Order'); order.value = 'recent'; order.listeners.change();
    button(root, 'Search notes').listeners.click(); await flush();
    assert.equal(reads[0].get('order'), 'recent');
    assert.match(root.textContent, /Latest saves only/);
    button(root, 'New note').listeners.click();
    edit(root, 'Note title', 'Recovery task'); edit(root, 'Note content', 'A completed task');
    const kind = field(root, 'Note type'); kind.value = 'episode'; kind.listeners.change();
    edit(root, 'Quality score (0–1)', '2');
    button(root, 'Save note').listeners.click(); await flush();
    assert.equal(writes.length, 0);
    edit(root, 'Quality score (0–1)', '0.9'); edit(root, 'Learnings', 'Check persisted state');
    edit(root, 'Session ID (optional)', 'session/known');
    button(root, 'Save note').listeners.click(); await flush();
    assert.match(root.textContent, /Connection lost/);
    button(root, 'Save note').listeners.click(); await flush();
    assert.deepEqual(writes[0], writes[1]);
    assert.deepEqual(writes[0].episode, { score: 0.9, learnings: 'Check persisted state', session_id: 'session/known' });
    assert.equal(writes[0].attributes.confidence, null);
    assert.match(root.textContent, /Previous save confirmed/);
    assert.equal(field(root, 'Learnings').value, 'Check persisted state');
  });
});

test("review uses an exact expiry cutoff and archival preserves uncertain retry identity", async () => {
  const writes = [], reads = [];
  await setup(async (path, options) => {
    if (options.method !== "POST") {
      reads.push(new URL(path, "http://localhost").searchParams);
      return page({ hits: [{ ...item(), excerpt: "Expired note" }] });
    }
    writes.push(options.body);
    if (writes.length === 1) throw new Error("Connection lost; retry this request");
    return { record: item({ revision: 3, archived: true }), replayed: true };
  }, async (_panel, root) => {
    const review = field(root, "Review filter"); review.value = "expired"; review.listeners.change();
    button(root, "Search notes").listeners.click(); await flush();
    assert.equal(reads[0].get("attention"), "expired");
    assert.ok(Number(reads[0].get("attention_at_ms")) > 0);
    field(root, "Archive Saved title").listeners.click(); await flush();
    assert.match(root.textContent, /Connection lost/);
    field(root, "Archive Saved title").listeners.click(); await flush();
    assert.deepEqual(writes[0], writes[1]);
    assert.equal(writes[0].action, "memory_archive");
    assert.equal(writes[0].expected_revision, 2);
    assert.equal(writes[0].memory_id, "note");
    assert.match(root.textContent, /Archived Saved title/);
    assert.equal(field(root, "Archive Saved title"), null);
  });
});

test("cleanup review keeps locked notes visible and bounds confidence before any request", async () => {
  let calls = 0;
  await setup(async (path) => {
    calls += 1;
    const params = new URL(path, "http://localhost").searchParams;
    assert.equal(params.get("max_confidence"), "0.2");
    return page({ hits: [{ ...item({ attributes: { read_only: true } }), excerpt: "Locked" }] });
  }, async (_panel, root) => {
    const review = field(root, "Review filter"); review.value = "low_confidence"; review.listeners.change();
    edit(root, "Maximum confidence (0–1)", "2");
    button(root, "Search notes").listeners.click(); await flush();
    assert.equal(calls, 0);
    edit(root, "Maximum confidence (0–1)", "0.2");
    button(root, "Search notes").listeners.click(); await flush();
    assert.equal(calls, 1); assert.match(root.textContent, /Locked · Open/);
    assert.equal(field(root, "Archive Saved title"), null);
  });
});

test("recall is opt-in and explicit mode survives a schema3 save", async () => {
  let sent;
  await setup(async (_path, options) => {
    sent = options.body;
    return { record: item({ ...sent, schema_version: 3, revision: 1 }), replayed: false };
  }, async (_panel, root) => {
    button(root, "New note").listeners.click();
    assert.equal(field(root, "Use in context").value, "off");
    edit(root, "Note title", "Preferences"); edit(root, "Note content", "Keep it portable");
    const mode = field(root, "Use in context"); mode.value = "pinned"; mode.listeners.change();
    button(root, "Save note").listeners.click(); await flush();
    assert.equal(sent.attributes.recall_mode, "pinned");
    assert.equal(field(root, "Use in context").value, "pinned");
    assert.match(root.textContent, /Saved · Revision 1/);
  });
});

test("inherited block controls save an explicit reference and keep local text optional", async () => {
  let sent;
  await setup(async (_path, options) => {
    sent = options.body;
    return { record: item({ ...sent, schema_version: 4, revision: 1 }), replayed: false };
  }, async (_panel, root) => {
    button(root, "New note").listeners.click(); edit(root, "Note title", "Core preferences");
    let choice = field(root, "Note type"); choice.value = "block"; choice.listeners.change();
    choice = field(root, "Block source"); choice.value = "inherited"; choice.listeners.change();
    assert.equal(field(root, "Local override (optional)").value, "");
    edit(root, "Source agent ID", "library-agent"); edit(root, "Source block ID", "preferences");
    choice = field(root, "Use in context");
    assert.deepEqual(choice.children.map((node) => node.value), ["off", "pinned"]);
    choice.value = "pinned"; choice.listeners.change();
    button(root, "Save note").listeners.click(); await flush();
    assert.deepEqual(sent.attributes.source_block, { capsule_id: "library-agent", memory_id: "preferences" });
    assert.equal(sent.content, ""); assert.match(root.textContent, /Saved · Revision 1/);
    edit(root, "Local override (optional)", "Local replacement");
    assert.equal(field(root, "Source block ID").value, "preferences");
  });
});

test("failed save retains draft and exact command; changed draft gets a new command", async () => {
  const calls = [];
  await setup(async (path, options) => {
    assert.equal(path, "/orchestrators/actions"); assert.equal(options.method, "POST");
    calls.push(options.body); throw new Error("Concurrent edit; reload latest");
  }, async (panel, root) => {
    assert.equal(calls.length, 0);
    button(root, "New note").listeners.click();
    edit(root, "Note title", "My title"); edit(root, "Note content", "My content");
    assert.equal(button(root, "Archive note").disabled, true);
    assert.ok(button(root, "Discard edits"));
    button(root, "Save note").listeners.click(); await flush();
    assert.equal(field(root, "Note content").value, "My content");
    assert.match(root.textContent, /Concurrent edit/);
    button(root, "Save note").listeners.click(); await flush();
    assert.deepEqual(calls[1], calls[0]);
    edit(root, "Note content", "Changed content");
    button(root, "Save note").listeners.click(); await flush();
    assert.notEqual(calls[2].command_id, calls[1].command_id);
  });
});

test("saved revisions are read only and dirty editor protects navigation", async () => {
  const calls = [];
  await setup(async (path, options) => {
    calls.push({ path, options }); const params = new URL(path, "http://localhost").searchParams;
    if (params.get("action") === "memory_search") return page({ hits: [{ ...item(), excerpt: "Saved" }] });
    if (params.get("action") === "memory_get") return item({ revision: Number(params.get("revision") || 2) });
    return { record: item({ ...options.body, schema_version: 2, revision: 3 }), replayed: false };
  }, async (panel, root) => {
    button(root, "Search notes").listeners.click(); await flush();
    button(root, "Open note").listeners.click(); await flush();
    button(root, "Previous revision").listeners.click(); await flush();
    assert.equal(field(root, "Note content").readOnly, true);
    assert.equal(button(root, "Save note"), null);
    button(root, "Back to current").listeners.click();
    edit(root, "Note content", "Edited");
    assert.equal(button(root, "Previous revision").disabled, true);
    assert.equal(button(root, "Open note").disabled, true);
    assert.equal(button(root, "Archive note").disabled, true);
    button(root, "Save note").listeners.click(); await flush();
    assert.equal(calls.at(-1).options.body.expected_revision, 2);
    assert.match(root.textContent, /Saved · Revision 3/);
    assert.equal(button(root, "Archive note").disabled, false);
  });
});

test("late response is discarded after scope switch and cancellation preserves same-scope draft", async () => {
  let finish, request;
  await setup((path, options) => { request = options; return new Promise((resolve) => { finish = resolve; }); }, async (panel, root) => {
    button(root, "Search notes").listeners.click();
    panel.setCapsule("sibling"); assert.equal(request.signal.aborted, true);
    finish(page({ hits: [{ ...item(), excerpt: "Old owner secret" }] })); await flush();
    assert.doesNotMatch(root.textContent, /Old owner secret/);
    button(root, "New note").listeners.click(); edit(root, "Note title", "Unsaved draft");
    panel.suspend(); panel.resume();
    assert.equal(field(root, "Note title").value, "Unsaved draft");
  });
});

test("search paging retains submitted filters and UTF-8 save bound is enforced", async () => {
  const calls = [];
  await setup(async (path) => { calls.push(path); return page({ next_after_id: calls.length === 1 ? "cursor" : null }); }, async (panel, root) => {
    edit(root, "Search memory", "café"); button(root, "Search notes").listeners.click(); await flush();
    edit(root, "Search memory", "unsubmitted"); button(root, "Next notes").listeners.click(); await flush();
    assert.equal(new URL(calls[1], "http://localhost").searchParams.get("query"), "café");
    button(root, "New note").listeners.click(); edit(root, "Note title", "Valid"); edit(root, "Note content", "😀".repeat(4097));
    button(root, "Save note").listeners.click(); await flush();
    assert.equal(calls.length, 2); assert.match(root.textContent, /content 16 KiB/);
  });
});

test("locked block is read only until operator unlock and metadata stays exact", async () => {
  const calls = [], attributes = { category: "preference", confidence: 0.8, valid_from_ms: 1000, valid_to_ms: 2000, invalidated: false, read_only: true };
  await setup(async (path, options) => {
    if (options?.method === "POST") { calls.push(options.body); return { record: item({ ...options.body, schema_version: 2, revision: 3 }) }; }
    if (path.includes("memory_search")) return page({ hits: [{ ...item(), excerpt: "Saved" }] });
    return item({ schema_version: 2, kind: "block", attributes });
  }, async (panel, root) => {
    button(root, "Search notes").listeners.click(); await flush();
    button(root, "Open note").listeners.click(); await flush();
    assert.equal(field(root, "Note content").readOnly, true);
    assert.equal(button(root, "Save note").disabled, true);
    const lock = field(root, "Locked"); lock.checked = false; lock.listeners.change();
    assert.equal(field(root, "Note content").readOnly, false);
    button(root, "Save note").listeners.click(); await flush();
    assert.deepEqual(calls[0].attributes, { ...attributes, read_only: false });
    assert.equal(calls[0].kind, "block");
    assert.match(root.textContent, /Saved · Revision 3/);
  });
});

test("relevance and date filters are explicit and invalid metadata never posts", async () => {
  const calls = [];
  await setup(async (path) => { calls.push(path); return page({ truncated: true }); }, async (panel, root) => {
    const order = field(root, "Order"); order.value = "relevance"; order.listeners.change();
    edit(root, "Minimum confidence (0–1)", "0.8");
    edit(root, "Valid at (local time)", "2026-09-13T12:00");
    button(root, "Search notes").listeners.click(); await flush();
    const query = new URL(calls[0], "http://localhost").searchParams;
    assert.equal(query.get("order"), "relevance");
    assert.equal(query.get("min_confidence"), "0.8");
    assert.equal(Number(query.get("valid_at_ms")), new Date("2026-09-13T12:00").getTime());
    assert.match(root.textContent, /Top matches only/);
    button(root, "New note").listeners.click();
    edit(root, "Note title", "Valid title"); edit(root, "Note content", "Content");
    edit(root, "Valid from (local time)", "2026-09-14T12:00");
    edit(root, "Valid until (local time)", "2026-09-13T12:00");
    button(root, "Save note").listeners.click(); await flush();
    assert.equal(calls.length, 1); assert.match(root.textContent, /Valid until must follow/);
  });
});
