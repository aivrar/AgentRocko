import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  STATIC_HTML_PREVIEW_HINT,
  classifyArtifact,
  renderRichArtifact,
  renderSandboxedIframe,
  wrapHtmlDocument
} from "../../src/agent_rocko/ui/canvas-renderers.js";
import {
  clearLocalMediaToken,
  defaultLocalMediaBaseUrl,
  localMediaToken,
  setLocalMediaToken
} from "../../src/agent_rocko/ui/canvas-workspace.js";
import {
  commitVmeTimelineEdit,
  vmeHistoryNeedsReset,
  vmeReceiptAnchor
} from "../../src/agent_rocko/ui/project-workspaces.js";
import { TimelineEditHistory } from "../../src/agent_rocko/ui/vme-timeline-edits.js";

// --- Minimal DOM for renderer checks -------------------------------------
class FakeElement {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = {};
    this.style = {};
    this.className = "";
    this.textContent = "";
    this.hidden = false;
  }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener() {}
}

function withFakeDocument(run) {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new FakeElement(tag), createTextNode: (text) => ({ textContent: text }) };
  try { return run(); } finally { globalThis.document = previous; }
}

function walk(node, visit) {
  visit(node);
  for (const child of node.children ?? []) walk(child, visit);
}

// --- S4-P2-02: PDF classification -----------------------------------------
test("classifyArtifact trusts an explicit MIME type over a .pdf suffix", () => {
  assert.equal(classifyArtifact("application/pdf", "report.bin"), "pdf");
  assert.equal(classifyArtifact("Application/PDF; charset=binary", "report"), "pdf");
  assert.equal(classifyArtifact("text/html", "report.pdf"), "html");
  assert.equal(classifyArtifact("image/svg+xml", "report.pdf"), "svg");
  assert.notEqual(classifyArtifact("text/plain", "evil.pdf"), "pdf");
  assert.equal(classifyArtifact("", "report.pdf"), "pdf");
  assert.equal(classifyArtifact(null, "Report.PDF"), "pdf");
  assert.equal(classifyArtifact("application/octet-stream", "report.pdf"), "pdf");
});

// --- S4-P2-01: srcdoc previews are static ---------------------------------
test("inline HTML previews are fully sandboxed static frames without blocked inline styles", () => {
  withFakeDocument(() => {
    const frame = renderSandboxedIframe(wrapHtmlDocument("<h1>Hi</h1>"), { title: "t" });
    assert.equal(frame.getAttribute("sandbox"), "");
    assert.doesNotMatch(frame.srcdoc, /<style/i);
    assert.match(frame.srcdoc, /<h1>Hi<\/h1>/);
    assert.equal(frame.referrerPolicy, "no-referrer");

    const container = renderRichArtifact({
      node: { label: "page.html" },
      manifest: { media_type: "text/html", size_bytes: 20 },
      text: "<script>alert(1)</script><p>x</p>",
      contentUrl: "/api/ui/v1/artifacts/sha256:aa/content"
    });
    const frames = [];
    const texts = [];
    walk(container, (node) => {
      if (node.tagName === "IFRAME") frames.push(node);
      if (typeof node.textContent === "string") texts.push(node.textContent);
    });
    assert.equal(frames.length, 1);
    assert.equal(frames[0].getAttribute("sandbox"), "");
    assert.ok(!frames[0].getAttribute("sandbox").includes("allow-scripts"));
    assert.ok(texts.includes(STATIC_HTML_PREVIEW_HINT));
  });
  const source = readFileSync(new URL("../../src/agent_rocko/ui/canvas-renderers.js", import.meta.url), "utf8");
  assert.doesNotMatch(source, /allowScripts:\s*true/);
  assert.doesNotMatch(source, /"allow-scripts"/);
});

// --- S4-P2-04: local-media token hygiene ----------------------------------
test("local-media token stays in memory, never in sessionStorage, and clears on pagehide", () => {
  const store = new Map([["ar.canvas.mediaToken", "legacy-secret"]]);
  const previousStorage = globalThis.sessionStorage;
  const previousWindow = globalThis.window;
  globalThis.sessionStorage = {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key)
  };
  globalThis.window = new EventTarget();
  try {
    setLocalMediaToken("secret-1");
    assert.equal(localMediaToken(), "secret-1");
    assert.equal(store.has("ar.canvas.mediaToken"), false, "legacy token key is removed");
    for (const value of store.values()) assert.notEqual(value, "secret-1");

    clearLocalMediaToken();
    assert.equal(localMediaToken(), "");

    setLocalMediaToken("secret-2");
    globalThis.window.dispatchEvent(new Event("pagehide"));
    assert.equal(localMediaToken(), "");
    setLocalMediaToken("secret-3");
    globalThis.window.dispatchEvent(new Event("beforeunload"));
    assert.equal(localMediaToken(), "");

    assert.equal(defaultLocalMediaBaseUrl({}), "");
    assert.equal(defaultLocalMediaBaseUrl({ localMediaBaseUrl: " http://127.0.0.1:7788 " }), "http://127.0.0.1:7788");
    assert.equal(defaultLocalMediaBaseUrl({ localMediaBaseUrl: () => "http://localhost:9000" }), "http://localhost:9000");
  } finally {
    clearLocalMediaToken();
    globalThis.sessionStorage = previousStorage;
    globalThis.window = previousWindow;
  }
  const source = readFileSync(new URL("../../src/agent_rocko/ui/canvas-workspace.js", import.meta.url), "utf8");
  assert.doesNotMatch(source, /127\.0\.0\.1:5000/);
  assert.doesNotMatch(source, /setItem\([^)]*mediaToken/);
});

// --- S4-P2-03: undo survives a failed post-commit reload ------------------
const selector = { kind: "named", name: "demo" };
const before = { selector, revision: 3, change_token: "tok-3" };
const anchorOf = (loaded) => `named:demo|${loaded.revision}|${loaded.change_token}`;
const receipt = (revision, inverse) => ({ project: selector, revision, change_token: `tok-${revision}`, inverse });

test("receipt anchors match the editor's loaded-project anchor format", () => {
  const committed = receipt(4, { type: "remove_clip", clip_id: "c1" });
  assert.equal(vmeReceiptAnchor(committed), anchorOf({ revision: 4, change_token: "tok-4" }));
  assert.equal(vmeReceiptAnchor({ project: { kind: "current" }, revision: 0, change_token: "current:x" }), "current|0|current:x");
  assert.equal(vmeReceiptAnchor(null), null);
});

test("history and anchor are recorded before the reload, and one transient reload failure is retried", async () => {
  const history = new TimelineEditHistory();
  const order = [];
  let loaded = before;
  let reloads = 0;
  const committed = receipt(4, { type: "remove_clip", clip_id: "c1" });
  const result = await commitVmeTimelineEdit({
    commit: async () => { order.push("commit"); return committed; },
    onCommitted: (value) => {
      order.push("record");
      history.record("Add clip", value.inverse);
      history.anchor = vmeReceiptAnchor(value);
    },
    reload: async () => {
      order.push("reload");
      reloads += 1;
      if (reloads === 1) throw new Error("network blip");
      return { selector, revision: 4, change_token: "tok-4" };
    },
    apply: (value) => { loaded = value; },
    onSyncError: () => assert.fail("a retried reload is not a sync error")
  });
  assert.equal(result, committed);
  assert.deepEqual(order, ["commit", "record", "reload", "reload"]);
  assert.equal(history.canUndo, true);
  assert.equal(history.anchor, anchorOf(loaded));
});

test("a reload that keeps failing does not fail the edit or wipe undo history", async () => {
  const history = new TimelineEditHistory();
  const committed = receipt(4, { type: "remove_clip", clip_id: "c1" });
  const syncErrors = [];
  const result = await commitVmeTimelineEdit({
    commit: async () => committed,
    onCommitted: (value) => {
      history.record("Add clip", value.inverse);
      history.anchor = vmeReceiptAnchor(value);
    },
    reload: async () => { throw new Error("server busy"); },
    apply: () => assert.fail("nothing to apply"),
    onSyncError: (error) => syncErrors.push(error.message)
  });
  assert.equal(result, committed);
  assert.deepEqual(syncErrors, ["server busy"]);
  assert.equal(history.canUndo, true);

  const pending = { anchor: vmeReceiptAnchor(committed), staleAnchor: anchorOf(before) };
  // The view still shows the pre-commit snapshot: keep history.
  assert.equal(vmeHistoryNeedsReset(history.anchor, anchorOf(before), pending), false);
  // A later revision-watch reload lands on the committed revision: keep history.
  assert.equal(vmeHistoryNeedsReset(history.anchor, anchorOf({ revision: 4, change_token: "tok-4" }), null), false);
  // Somebody else edited after our commit: reset as before.
  assert.equal(vmeHistoryNeedsReset(history.anchor, anchorOf({ revision: 5, change_token: "tok-5" }), pending), true);
});

test("undo advances the stack and anchor from its receipt even when the reload fails", async () => {
  const history = new TimelineEditHistory();
  history.record("Add clip", { type: "remove_clip", clip_id: "c1" });
  history.anchor = anchorOf({ revision: 4, change_token: "tok-4" });
  const undoReceipt = receipt(5, { type: "add_clip", clip: { id: "c1" } });
  const errors = [];
  const result = await commitVmeTimelineEdit({
    commit: () => history.undo(async (command) => {
      assert.deepEqual(command, { type: "remove_clip", clip_id: "c1" });
      return undoReceipt;
    }),
    onCommitted: (value) => { history.anchor = vmeReceiptAnchor(value); },
    reload: async () => { throw new Error("offline"); },
    apply: () => {},
    onSyncError: (error) => errors.push(error.message)
  });
  assert.equal(result, undoReceipt);
  assert.equal(history.canUndo, false);
  assert.equal(history.canRedo, true);
  assert.equal(history.anchor, "named:demo|5|tok-5");
  assert.deepEqual(errors, ["offline"]);
});

test("an aborted post-commit reload is not reported as a sync failure", async () => {
  const controller = new AbortController();
  const errors = [];
  const committed = receipt(4, { type: "remove_clip", clip_id: "c1" });
  const result = await commitVmeTimelineEdit({
    commit: async () => { controller.abort(); return committed; },
    reload: async () => assert.fail("no reload after abort"),
    apply: () => {},
    onSyncError: (error) => errors.push(error),
    signal: controller.signal
  });
  assert.equal(result, committed);
  assert.deepEqual(errors, []);
});
