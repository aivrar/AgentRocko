import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { createStoragePanel } from "../../src/agent_rocko/ui/storage-panel.js";

// SK5: a cleaned item's Media Player shows a disabled "File cleaned" control, never a Download link to the raw 410
// answer; the cleaned note is styled. SK2: an unset keep_media_days says the 30-day default plainly.

const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const cssSource = readFileSync(new URL("../../src/agent_rocko/ui/app.css", import.meta.url), "utf8");

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this._text = ""; this.dataset = {}; this.listeners = {};
    this.attributes = {}; this.disabled = false; this.hidden = false; this.checked = false; this.value = ""; this.className = "";
    this.classList = { add: () => {} };
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c?.textContent ?? String(c)).join(""); }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this._text = ""; this.children = [...c]; }
  addEventListener(name, f) { this.listeners[name] = f; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
}

function all(node, match, out = []) {
  if (match(node)) out.push(node);
  for (const child of node.children ?? []) if (child?.children) all(child, match, out);
  return out;
}

function element(tag, className = "", text = "") {
  const node = new Node(tag);
  node.className = className;
  if (text) node.textContent = text;
  return node;
}

function stageRenderer(previewState) {
  const start = appSource.indexOf("  function renderStage(");
  const end = appSource.indexOf("  function renderPlayerInspector(", start);
  assert.ok(start >= 0 && end > start);
  const names = ["element", "previewState", "mediaArtifactTitle", "artifactMediaFamily", "artifactClient",
    "MEDIA_DOWNLOAD_EXTENSIONS", "artifactBareMediaType", "mediaPlayerKind", "mediaTypeMark", "MEDIA_CLEANED_WORDS",
    "loadMedia", "renderPlayerControls", "makeNativeElement"];
  return new Function(...names, `${appSource.slice(start, end)}; return renderStage;`)(
    element, previewState, () => "Clip", () => "video",
    { nativeContentPath: (id) => `/api/ui/v1/artifacts/${id}/content` },
    { "video/mp4": "mp4" }, (type) => type, () => "video", () => "VID", "Media cleaned", () => {}, () => {}, () => element("video"));
}

const MANIFEST = { artifact_id: "sha256:" + "a".repeat(64), sha256: "a".repeat(64), media_type: "video/mp4" };

test("a cleaned item offers no Download link, only a disabled 'File cleaned' control", () => {
  const stage = stageRenderer({ status: "cleaned", error: "Media cleaned" })(MANIFEST);
  assert.equal(all(stage, (n) => n.tagName === "A").length, 0, "no link to the raw 410 answer");
  const [control] = all(stage, (n) => n.tagName === "BUTTON");
  assert.equal(control.tagName, "BUTTON");
  assert.equal(control.type, "button");
  assert.equal(control.disabled, true);
  assert.equal(control.attributes["aria-disabled"], "true");
  assert.equal(control.textContent, "File cleaned");
  assert.ok(control.title);
  assert.equal(all(stage, (n) => n.className === "media-cleaned").length, 1);
});

test("every other state keeps the normal Download link", () => {
  for (const status of ["idle", "loading", "error", "text", "native"]) {
    const stage = stageRenderer({ status })(MANIFEST);
    const link = all(stage, (n) => n.dataset.focusKey === "media.player.download")[0];
    assert.equal(link.tagName, "A", status);
    assert.equal(link.href, `/api/ui/v1/artifacts/${MANIFEST.artifact_id}/content`);
    assert.equal(link.download, `artifact-${"a".repeat(16)}.mp4`);
    assert.equal(link.textContent, "Download video");
  }
});

test("a focused Download link gives focus to the cleaned notice when the file is cleaned", () => {
  const ready = stageRenderer({ status: "native" })(MANIFEST);
  const [download] = all(ready, (n) => n.tagName === "A");
  const stage = stageRenderer({ status: "cleaned" })(MANIFEST);
  const [note] = all(stage, (n) => n.dataset.mediaCleaned === "true");
  let focusOptions;
  note.focus = (options) => { focusOptions = options; };
  note.matches = (selector) => selector === ":disabled" && note.disabled;
  const workspacePanel = {
    querySelectorAll: (selector) => selector === "[data-focus-key]" ? all(stage, (n) => n.dataset.focusKey) : [],
  };
  const start = appSource.indexOf("function restoreWorkspaceFocus(");
  const end = appSource.indexOf("function rerenderCurrentWorkspace(", start);
  assert.ok(start >= 0 && end > start);
  const restoreFocus = new Function("runtime", "elements", "requestAnimationFrame",
    `${appSource.slice(start, end)}; return restoreWorkspaceFocus;`)(
    { disposed: false }, { workspacePanel }, (run) => run());

  restoreFocus(download.dataset.focusKey);

  assert.equal(note.tabIndex, -1);
  assert.deepEqual(focusOptions, { preventScroll: true });
});

test("the cleaned note has its own styling from the theme tokens", () => {
  const rule = cssSource.match(/\n\.media-cleaned \{([^}]*)\}/);
  assert.ok(rule, ".media-cleaned rule is present");
  for (const declaration of ["display: inline-block", "border: 1px solid var(--border)", "background: var(--surface-raised)",
                             "color: var(--text-secondary)", "border-radius: var(--radius-small)"]) {
    assert.ok(rule[1].includes(declaration), declaration);
  }
});

async function settle() { for (let i = 0; i < 8; i += 1) await new Promise((r) => setImmediate(r)); }

function withDocument(f) {
  return async () => {
    const previous = globalThis.document;
    globalThis.document = { createElement: (tag) => new Node(tag) };
    try { await f(); } finally { globalThis.document = previous; }
  };
}

const STATUS = { schema_version: 1, running: null, last_inventory: null, last_plan: null, last_apply: null, last_error: null,
  keep_settings: { readable: true }, freed_by_cleanups: { readable: true, freed_bytes: 0 }, categories: [], mutates: false };

async function panelWith(settings) {
  const applicationClient = { async invoke(path, { body }) {
    if (path === "/models/fleet") return { harness: { saved: { revision: 1, settings } } };
    if (body.action === "status") return STATUS;
    throw new Error("unexpected");
  } };
  const panel = createStoragePanel({ applicationClient, confirm: () => true, setTimer: () => 1, clearTimer: () => {} });
  await settle();
  return panel;
}

const defaultNote = (panel) => all(panel.element, (n) => n.dataset.keepMediaDefault === "true");

test("an unset media keep says the 30-day default plainly; a saved choice does not", withDocument(async () => {
  const unset = await panelWith({ keep_work_days: 14 });
  const [note] = defaultNote(unset);
  assert.equal(note.hidden, false, "the default note is shown");
  assert.match(note.textContent, /Using the 30-day default for unreferenced generated media\./);
  assert.match(note.textContent, /uploads and imports are never cleaned automatically; choose Forever/);
  for (const saved of [0, 90]) {
    const [savedNote] = defaultNote(await panelWith({ keep_media_days: saved }));
    assert.equal(savedNote.hidden, true, String(saved));
  }
}));

test("typing or clearing days updates the mounted default note before Save", withDocument(async () => {
  const panel = await panelWith({});
  const mediaInputs = () => all(panel.element, (n) => n.attributes["aria-label"] === "Days generated media is kept");
  const [input] = mediaInputs();
  const [note] = defaultNote(panel);

  for (const event of ["input", "change"]) {
    input.value = "90";
    input.listeners[event]();
    assert.equal(note.hidden, true, event);

    input.value = "";
    input.listeners[event]();
    assert.equal(note.hidden, false, event);
    assert.equal(mediaInputs()[0], input, "the field stays mounted");
    assert.equal(defaultNote(panel)[0], note, "the note stays mounted");
  }
}));
