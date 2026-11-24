import assert from "node:assert/strict";
import test from "node:test";
import {
  createExecutionHistoryPanel, validateExecutionPage, validateExecutionRecall, validateExecutionRecord
} from "../../src/agent_rocko/ui/execution-history-panel.js";

function hit(overrides = {}) {
  return { schema_version: "1.0.0", record_id: "a".repeat(64), stream_id: "operation/one", sequence: 4,
    selector: "result", capsule_id: "worker", operation_id: "one", workload_id: "work", attempt: 1,
    tool_id: "repository.read", tool_version: "1.0.0", role_id: "worker", status: "succeeded",
    event_type: "mediated_tool.succeeded", event_hash: "b".repeat(64), payload_sha256: "c".repeat(64),
    content_sha256: "d".repeat(64), size_bytes: 4, representation: "artifact_utf8", graph_event_hash: "e".repeat(64),
    graph_sha256: "f".repeat(64), prepared_event_hash: "1".repeat(64), plan_event_hash: null,
    receipt_sha256: "2".repeat(64), ...overrides };
}
const page = (owner = "worker") => ({ schema_version: "1.0.0", hits: [hit({ capsule_id: owner })], next_cursor: null,
  coverage: { body_indexed: false, coverage_complete: false } });

test("execution shapes reject owner, field, type and completeness drift", () => {
  assert.equal(validateExecutionPage(page(), "worker").hits.length, 1);
  for (const overrides of [{ capsule_id: "sibling" }, { role_id: null }, { tool_version: 1 },
    { arbitrary_body: "secret" }, { record_id: "not-a-hash" }, { size_bytes: 2097153 }]) {
    assert.throws(() => validateExecutionRecord(hit(overrides), "worker"));
  }
  assert.throws(() => validateExecutionPage({ ...page(), coverage: { body_indexed: true } }));
});

test("recall requires exact selected receipt, byte offset and complete UTF-8 pages", () => {
  const expected = hit();
  const valid = { ...expected, content: "😀", offset: 0, next_offset: null };
  assert.equal(validateExecutionRecall(valid, expected), valid);
  for (const overrides of [{ receipt_sha256: "0".repeat(64) }, { content: "a" }, { offset: 1 },
    { next_offset: 0 }, { next_offset: 4 }, { content: "😀x" }]) {
    assert.throws(() => validateExecutionRecall({ ...valid, ...overrides }, expected));
  }
});

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}
function find(root, label) {
  if (root.tag === "button" && root.textContent === label) return root;
  for (const child of root.children) { const found = find(child, label); if (found) return found; }
  return null;
}
function findLabel(root, label) {
  if (root.attributes["aria-label"] === label) return root;
  for (const child of root.children) { const found = findLabel(child, label); if (found) return found; }
  return null;
}
const flush = () => new Promise((resolve) => setImmediate(resolve));

test("content query survives paging and an empty batch does not claim absence", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  const calls = [];
  try {
    const panel = createExecutionHistoryPanel({ capsuleId: "worker", applicationClient: {
      invoke: async (path) => { calls.push(path); return { ...page(), hits: [], next_cursor: calls.length === 1 ? "next" : null }; }
    } });
    const query = findLabel(panel.element, "Search saved content");
    query.value = "saved result & details"; query.listeners.input();
    find(panel.element, "Browse").listeners.click(); await flush();
    assert.match(panel.element.textContent, /No matches in this batch/);
    findLabel(panel.element, "Search saved content").value = "unsubmitted draft";
    findLabel(panel.element, "Search saved content").listeners.input();
    find(panel.element, "Next results").listeners.click(); await flush();
    for (const path of calls) assert.equal(new URL(path, "http://localhost").searchParams.get("query"), "saved result & details");
    assert.equal(new URL(calls[1], "http://localhost").searchParams.get("cursor"), "next");
    panel.setCapsule("sibling");
    assert.equal(findLabel(panel.element, "Search saved content").value, "");
    panel.dispose();
  } finally { globalThis.document = previous; }
});

test("execution panel has no automatic scan and rejects a late response after scope changes", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  const calls = [];
  let finish;
  try {
    const panel = createExecutionHistoryPanel({ capsuleId: "worker", applicationClient: {
      invoke: (path, options) => { calls.push({ path, ...options }); return new Promise((resolve) => { finish = resolve; }); }
    } });
    assert.equal(calls.length, 0);
    find(panel.element, "Browse").listeners.click();
    assert.equal(calls.length, 1);
    assert.match(calls[0].path, /capsule_id=worker/);
    panel.setCapsule("sibling");
    assert.equal(calls[0].signal.aborted, true);
    finish(page()); await flush();
    assert.equal(find(panel.element, "Open"), null);
    assert.ok(!panel.element.textContent.includes("repository.read"));
    panel.dispose();
  } finally { globalThis.document = previous; }
});

test("explicit refresh is one batch; recall and paging never refresh or repeat tools", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  const calls = [];
  try {
    const panel = createExecutionHistoryPanel({ capsuleId: "worker", applicationClient: {
      invoke: async (path) => {
        calls.push(path);
        if (path.includes("action=refresh_execution")) return {};
        if (path.includes("action=search_execution")) return page();
        if (path.includes("action=recall_execution")) return { ...hit(), content: "😀", offset: 0, next_offset: null };
        assert.fail("Unexpected endpoint");
      }
    } });
    const operation = findLabel(panel.element, "Saved work operation ID");
    operation.value = "operation/worker-1";
    operation.listeners.input();
    find(panel.element, "Refresh").listeners.click(); await flush();
    assert.equal(calls.length, 2);
    assert.match(calls[0], /action=refresh_execution&operation_id=operation%2Fworker-1/);
    assert.match(calls[1], /operation_id=operation%2Fworker-1/);
    find(panel.element, "Open").listeners.click(); await flush();
    assert.equal(calls.length, 3);
    assert.ok(panel.element.textContent.includes("😀"));
    panel.suspend();
    assert.ok(!panel.element.textContent.includes("😀"));
    panel.dispose();
  } finally { globalThis.document = previous; }
});
