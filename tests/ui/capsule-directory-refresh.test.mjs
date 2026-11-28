import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import {configureAgentPicker,rememberAgentVisit} from '../../src/agent_rocko/ui/agent-picker.js';

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(source);
  assert.ok(match);
  return source.slice(match.index, source.indexOf("\n}", match.index) + 2);
}
const names = ["isOrchestratorCapsule", "capsuleDirectorySourceToken", "refreshCapsuleNames", "refreshCapsuleDirectory"];

test("Home identifies the discovered coordinator when the directory page omits it", () => {
  const uiState = { capsules: [], capsuleNames:new Map(), selectedCapsuleId: "rocko", masterCapsuleId: "rocko", selectedCapsuleIdentity: null };
  const label = vm.runInNewContext(`${declaration("capsuleLabel")}\n${declaration("selectedCapsuleLabel")}\nselectedCapsuleLabel`, { uiState });
  assert.equal(label(), "Rocko");
  assert.equal(uiState.capsules.length, 0, "a display fallback does not invent a directory record");
  uiState.selectedCapsuleId = "off-page";
  uiState.selectedCapsuleIdentity = { capsule_id: "off-page", capsule_kind: "sub_orchestrator" };
  assert.equal(label(), "off-page");
  uiState.capsuleNames.set('off-page','Research assistant');
  assert.equal(label(),'Research assistant');
  uiState.capsuleNames.clear();
  uiState.selectedCapsuleIdentity = { capsule_id: "unrelated", capsule_kind: "master_orchestrator" };
  assert.equal(label(), "off-page", "an unrelated cached identity cannot label this agent");
});
function capsule(id, kind = "sub_orchestrator") {
  return { entity_kind: "capsule", capsule_id: id, capsule_kind: kind };
}
function section(items, { hash = "a".repeat(64), revision = 7, generation = "graph", more = false } = {}) {
  return { items, page: { has_more: more, next_item_id: items.at(-1)?.capsule_id ?? null },
    omitted_item_count: 0, health: { state: "available", freshness: "fresh" },
    watermark: { generation, revision, change_token: hash } };
}
function harness({ maxPages = 8 } = {}) {
  const runtime = { capsuleRefreshEpoch: 0, capsuleDirectoryToken: null, disposed: false };
  const uiState = { capsules: [], capsuleNames:new Map(), selectedCapsuleId: null, masterCapsuleId: null,
    capsuleDirectory: { status: "idle", error: false, truncated: false } };
  const calls = [], pages = [], nameReads=[];
  const api = vm.runInNewContext(`${names.map(declaration).join("\n")}\nrefreshCapsuleDirectory`, {
    runtime, uiState, WORK_VIEW_LIMITS: { maxCapsules: 256, maxCapsuleContinuationPages: maxPages },
    capsuleDirectoryDisplaySignature: () => JSON.stringify(uiState),
    capsuleDirectoryRouteVisible: () => false,
    refreshCapsuleDirectoryWorkspace() {},
    async readAuthorizedCapsuleNames() {nameReads.push(true); if (harnessNameResult instanceof Error) throw harnessNameResult; return new Map(harnessNameResult);},
    productStateClient: { async readSupplementalPage(...args) {
      calls.push(args);
      const next = pages.shift();
      if (next instanceof Error) throw next;
      assert.ok(next, "unexpected extra directory page");
      return { section: next };
    } }
  });
  let harnessNameResult=[];
  return { runtime, uiState, calls, pages, nameReads, setNames(value){harnessNameResult=value;},
    read: (first) => api({ supplemental: { "orchestrator-graph": first } }) };
}

test("master remains selectable beyond the paging limit without scanning more pages", async () => {
  const h = harness({ maxPages: 0 });
  h.uiState.masterCapsuleId = "rocko";
  h.uiState.selectedCapsuleId = "rocko";
  await h.read(section([capsule("a-worker")], { more: true }));
  assert.equal(h.calls.length, 0);
  assert.equal(h.uiState.capsuleDirectory.truncated, true);
  assert.equal(h.uiState.selectedCapsuleId, "rocko");
  const select = vm.runInNewContext(`${declaration('selectableOrchestrators')}\nselectableOrchestrators`, { uiState: h.uiState });
  assert.deepEqual(Array.from(select(), c => c.capsule_id), ["rocko", "a-worker"]);
  assert.equal(h.uiState.capsules.length, 1, "navigation does not invent directory metadata");
  h.uiState.capsules.unshift(capsule("rocko", "master_orchestrator"));
  assert.deepEqual(Array.from(select(), c => c.capsule_id), ["rocko", "a-worker"]);
});

test('authorized names are separate from global summaries and cleared when access fails',async()=>{
  const h=harness();h.setNames([['rocko','Rocko'],['worker','Research assistant']]);
  await populate(h);
  assert.equal(h.uiState.capsuleNames.get('worker'),'Research assistant');
  assert.equal(h.uiState.capsules[1].name,undefined,'global metadata is not widened');
  h.setNames(new Error('permission denied'));
  await h.read(section([capsule('rocko','master_orchestrator')],{revision:8}));
  await h.runtime.capsuleNamesPromise;
  assert.equal(h.uiState.capsuleNames.size,0);
  assert.equal(h.uiState.capsuleNamesError,true);
});

test("directory arriving before discovery does not select an unrelated agent", async () => {
  const h = harness({ maxPages: 0 });
  await h.read(section([capsule("a-worker")], { more: true }));
  assert.equal(h.uiState.selectedCapsuleId, null);
  const initialize = vm.runInNewContext(`${declaration('initializeOrchestratorSelection')}\ninitializeOrchestratorSelection`, {
    runtime: h.runtime, uiState: Object.assign(h.uiState, { route: { workspaceId: 'chat' } }),
    orchestratorClient: { capabilities: async () => ({ masterCapsuleId: 'rocko' }) },
    rerenderCurrentWorkspace() {}, reportBrowserError(_context, error) { throw error; }
  });
  await initialize();
  assert.equal(h.uiState.selectedCapsuleId, 'rocko');
  assert.equal(h.uiState.masterCapsuleId, 'rocko');
});
test("Rocko's lookup asks again after a failed first session until the server answers, with no reload", async () => {
  // Source188 (auditor 103009 item 5): one failed first call left the picker waiting until a reload.
  const { FirstPartyApplicationClient } = await import("../../src/agent_rocko/ui/application-client.js");
  const { OrchestratorClient } = await import("../../src/agent_rocko/ui/orchestrator-client.js");
  const session = { schema_version: 1, session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43),
    api_prefix: "/api/ui/v1", expires_at_ms: 9e12, idle_timeout_seconds: 900 };
  const capabilities = { actions: ["capabilities", "capsule", "operation", "snapshot"], graph_id: "agent-rocko",
    master_capsule_id: "rocko" };
  const json = (body) => { const raw = JSON.stringify(body); return new Response(raw, { status: 200,
    headers: { "Content-Type": "application/json", "Content-Length": String(Buffer.byteLength(raw)) } }); };
  let up = false;
  const paths = [];
  const fetchImpl = async (path) => {
    paths.push(path);
    if (!up) throw new TypeError("fetch failed");
    return json(path === "/api/ui/session" ? session : { ok: true, result: capabilities });
  };
  const timers = [], reports = [];
  let draws = 0;
  const uiState = { capsules: [], masterCapsuleId: null, selectedCapsuleId: null, selectedCapsuleIdentity: null,
    route: { workspaceId: "chat" } };
  const runtime = { disposed: false, orchestratorDiscoveryTimer: null };
  const retries = /^const STARTUP_DISCOVERY_RETRY_MS = .*$/m.exec(source)[0];
  const { initialize, selectable } = vm.runInNewContext(`${retries}\n${declaration("initializeOrchestratorSelection")}
${declaration("selectableOrchestrators")}\n({ initialize: initializeOrchestratorSelection, selectable: selectableOrchestrators })`, {
    runtime, uiState, orchestratorClient: new OrchestratorClient(new FirstPartyApplicationClient({ fetchImpl })),
    setTimeout: (callback, ms) => timers.push({ callback, ms }),
    rerenderCurrentWorkspace() { draws += 1; }, reportBrowserError(context) { reports.push(context); }
  });
  const until = async (check) => {
    const deadline = Date.now() + 2000;
    while (!check()) { assert.ok(Date.now() < deadline, "fixture deadline"); await new Promise(r => setImmediate(r)); }
  };
  await initialize();
  assert.equal(paths[0], "/api/ui/session");
  assert.deepEqual(timers.map(t => t.ms), [500]);
  assert.equal(selectable().length, 0, "the picker waits");
  timers.shift().callback();
  await until(() => timers.length === 1);
  assert.equal(timers[0].ms, 1000, "still down: it backs off and asks again");
  up = true;
  timers.shift().callback();
  await until(() => uiState.masterCapsuleId !== null);
  assert.equal(selectable()[0].capsule_id, "rocko", "the picker has Rocko without a reload");
  assert.equal(uiState.selectedCapsuleId, "rocko");
  assert.equal(draws, 1);
  assert.equal(timers.length, 0);
  assert.deepEqual(reports, ["master orchestrator discovery"], "reported once, not every try");
  assert.match(declaration("orchestratorSelector"), /"Starting…"/);
});

async function populate(h, options = {}) {
  const first = section([capsule("rocko", "master_orchestrator")], { ...options, more: true });
  h.pages.push(section([capsule("worker")], options));
  await h.read(first);
  assert.equal(h.calls.length, 1);
  return first;
}

test("unchanged verified graph reuses the complete directory without more requests", async () => {
  const h = harness();
  const first = await populate(h);
  h.uiState.selectedCapsuleId = "worker";
  await h.read(first); await h.read(first);
  assert.equal(h.calls.length, 1);
  assert.equal(h.nameReads.length,1,'unchanged graph reuses authorized labels too');
  assert.equal(h.uiState.selectedCapsuleId, "worker");
  assert.equal(h.uiState.capsules.length, 2);
});

for (const options of [{ hash: "b".repeat(64) }, { revision: 8 }, { generation: "replacement" }]) {
  test(`changed graph identity refetches off-page agents ${JSON.stringify(options)}`, async () => {
    const h = harness();
    await populate(h);
    h.pages.push(section([capsule("new-worker")], options));
    await h.read(section([capsule("rocko", "master_orchestrator")], { ...options, more: true }));
    assert.equal(h.calls.length, 2);
    assert.ok(h.uiState.capsules.some(c => c.capsule_id === "new-worker"));
  });
}

test("mixed graph versions across pages cannot authorize later reuse", async () => {
  const h = harness();
  const first = section([capsule("rocko", "master_orchestrator")], { more: true });
  h.pages.push(section([capsule("worker")], { hash: "b".repeat(64) }));
  await h.read(first);
  assert.equal(h.runtime.capsuleDirectoryToken, null);
  h.pages.push(section([capsule("worker")]));
  await h.read(first);
  assert.equal(h.calls.length, 2);
});

test("failed continuation clears reuse and retries on the next refresh", async () => {
  const h = harness();
  const first = await populate(h);
  h.uiState.capsuleDirectory.error = true;
  h.pages.push(new Error("failed page"));
  await assert.rejects(h.read(first), /failed page/);
  assert.equal(h.runtime.capsuleDirectoryToken, null);
  h.pages.push(section([capsule("worker")]));
  await h.read(first);
  assert.equal(h.calls.length, 3);
  assert.equal(h.uiState.capsuleDirectory.error, false);
});

test("unavailable directory cannot retain previously cached agents", async () => {
  const h = harness();
  await populate(h);
  const missing = section([]);
  missing.health = { state: "unavailable", freshness: "unknown" };
  await h.read(missing);
  assert.equal(h.runtime.capsuleDirectoryToken, null);
  assert.equal(h.uiState.capsules.length, 0);
  assert.equal(h.uiState.capsuleDirectory.status, "unavailable");
});

for (const change of [s => { s.watermark.change_token = null; }, s => { s.health.freshness = "stale"; },
  s => { s.omitted_item_count = 1; }]) {
  test(`missing token or unhealthy page prevents reuse ${String(change)}`, async () => {
    const h = harness();
    const first = section([capsule("rocko", "master_orchestrator")], { more: true });
    change(first);
    for (let i = 0; i < 2; i++) {
      h.pages.push(section([capsule("worker")]));
      await h.read(first);
    }
    assert.equal(h.calls.length, 2);
    assert.equal(h.runtime.capsuleDirectoryToken, null);
  });
}

test("disposal during pagination cannot publish a reusable directory", async () => {
  const h = harness();
  const first = section([capsule("rocko", "master_orchestrator")], { more: true });
  h.pages.push(section([capsule("worker")]));
  const reading = h.read(first);
  h.runtime.disposed = true;
  await reading;
  assert.equal(h.runtime.capsuleDirectoryToken, null);
  assert.equal(h.uiState.capsules.length, 0);
});


test("explicitly resolved off-page agent survives a bounded directory refresh", async () => {
  const h = harness({ maxPages: 0 });
  h.uiState.masterCapsuleId = "rocko";
  h.uiState.selectedCapsuleId = "z-worker";
  h.uiState.selectedCapsuleIdentity = capsule("z-worker", "worker");
  await h.read(section([capsule("a-worker")], { more: true }));
  assert.equal(h.uiState.selectedCapsuleId, "z-worker");
  const choices = vm.runInNewContext(`${declaration('selectableOrchestrators')}\nselectableOrchestrators`, { uiState: h.uiState });
  assert.deepEqual(Array.from(choices(), c => c.capsule_id), ["rocko", "a-worker", "z-worker"]);
  assert.equal(h.calls.length, 0, "explicit navigation never starts an unbounded directory scan");
});


function selectorHarness(resolveCapsule) {
  class Element {
    constructor(tag, css = "", text = "") { this.tagName = tag; this.className = css; this.textContent = text;
      this.children = []; this.dataset = {}; this.attributes = {}; this.listeners = {}; this.isConnected = true; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children=[...children]; }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(name, listener) { this.listeners[name] = listener; }
    focus() { this.focused = true; }
  }
  const uiState = { capsules: [capsule("rocko", "master_orchestrator")], masterCapsuleId: "rocko",
    selectedCapsuleId: "rocko", agentLookupDraft: "" };
  const rerenders = [];
  const documentRef={addEventListener(){},createElement:tag=>new Element(tag),createTextNode:text=>new Element('#text','',text)};
  const render = vm.runInNewContext(`${declaration('selectableOrchestrators')}\n${declaration('orchestratorSelector')}\norchestratorSelector`, {
    uiState, runtime: { disposed: false }, element: (tag, css, text) => new Element(tag, css, text),
    capsuleLabel: capsule => capsule.capsule_id, orchestratorClient: { resolveCapsule },
    configureAgentPicker:options=>configureAgentPicker({...options,documentRef}),rememberAgentVisit,
    rerenderCurrentWorkspace: options => rerenders.push(options)
  });
  const root = render();
  const find = (predicate, tree = root) => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(tree); };
  return { uiState, root, find, render, rerenders, submit: () => find(n => n.tagName === "form").listeners.submit({ preventDefault() {} }) };
}

test("off-page lookup is authorized, single-flight, and changes selection only after success", async () => {
  let release; let calls = 0;
  const h = selectorHarness(async id => { calls++; await new Promise(resolve => { release = resolve; });
    return { capsuleId: id, capsuleKind: "worker", name: "Worker", status: "active" }; });
  h.find(n => n.tagName === "input").value = "z-worker";
  const request = h.submit(); await h.submit();
  assert.equal(calls, 1);
  assert.equal(h.uiState.selectedCapsuleId, "rocko");
  release(); await request;
  assert.equal(h.uiState.selectedCapsuleId, "z-worker");
  assert.equal(h.uiState.selectedCapsuleIdentity.capsule_kind, "worker");
  assert.equal(h.rerenders.length, 1);
});

test("failed or detached lookup cannot replace the current agent", async () => {
  const failed = selectorHarness(async () => { throw new Error("No read permission"); });
  failed.find(n => n.tagName === "input").value = "private-worker";
  await failed.submit();
  assert.equal(failed.uiState.selectedCapsuleId, "rocko");
  assert.equal(failed.find(n => n.attributes.role === "status").textContent, "No read permission");
  let release;
  const detached = selectorHarness(async id => { await new Promise(resolve => { release = resolve; }); return { capsuleId: id }; });
  detached.find(n => n.tagName === "input").value = "late-worker";
  const request = detached.submit(); detached.root.isConnected = false; release(); await request;
  assert.equal(detached.uiState.selectedCapsuleId, "rocko");
  assert.equal(detached.rerenders.length, 0);
});


test("agent lookup disclosure and draft survive a conversation refresh", () => {
  const h = selectorHarness(async () => { throw new Error("No lookup expected"); });
  const lookup = h.find(n => n.tagName === "details");
  const input = h.find(n => n.tagName === "input");
  lookup.open = true; lookup.listeners.toggle();
  input.value = "nested-worker"; input.listeners.input();
  const refreshed = h.render();
  assert.equal(h.find(n => n.tagName === "details", refreshed).open, true);
  assert.equal(h.find(n => n.tagName === "input", refreshed).value, "nested-worker");
  lookup.isConnected = false; lookup.open = false; lookup.listeners.toggle();
  assert.equal(h.uiState.agentLookupOpen, true, "detached toggle cannot collapse the current disclosure");
  const current = h.find(n => n.tagName === "details", refreshed);
  current.open = false; current.listeners.toggle();
  assert.equal(h.find(n => n.tagName === "details", h.render()).open, false);
  assert.equal(h.uiState.selectedCapsuleId, "rocko");
  assert.equal(h.rerenders.length, 0);
});


function softRefreshHarness({ tabId = "conversation", hook = true, selector = true } = {}) {
  const uiState = { route: { workspaceId: "chat", tabId }, selectedCapsuleId: "rocko", productState: { updatedAtMs: 1 } };
  const calls = { replaced: 0, rerenders: 0, restored: [], hooks: [] };
  const found = selector ? { replaceWith() { calls.replaced += 1; } } : null;
  const refresh = vm.runInNewContext(`${declaration("refreshCapsuleDirectoryWorkspace")}\nrefreshCapsuleDirectoryWorkspace`, {
    uiState, elements: { workspacePanel: { querySelector: () => found } },
    currentWorkspaceFocusKey: () => "conversation.prompt",
    invokeActiveMountHook: (...args) => { calls.hooks.push(args[0]); return hook; },
    orchestratorSelector: () => ({}), restoreWorkspaceFocus: key => calls.restored.push(key),
    rerenderCurrentWorkspace: () => { calls.rerenders += 1; }
  });
  return { uiState, calls, refresh };
}

test("a same-agent directory refresh on the conversation tab replaces only the selector and keeps the composer", () => {
  const h = softRefreshHarness();
  h.refresh("rocko");
  assert.equal(h.calls.replaced, 1);
  assert.equal(h.calls.rerenders, 0, "the composer is never torn down");
  assert.deepEqual(h.calls.hooks, ["onProductState"]);
  assert.deepEqual(h.calls.restored, ["conversation.prompt"]);
});

test("switching agent, no prior agent, a missing hook or another tab still fully rerenders", () => {
  for (const [options, previous] of [[{}, "other"], [{}, null], [{ hook: false }, "rocko"], [{ selector: false }, "rocko"],
    [{ tabId: "canvas" }, "rocko"]]) {
    const h = softRefreshHarness(options);
    h.refresh(previous);
    assert.equal(h.calls.rerenders, 1, JSON.stringify([options, previous]));
    assert.equal(h.calls.replaced, 0);
  }
  const process = softRefreshHarness({ tabId: "process" });
  process.refresh("rocko");
  assert.equal(process.calls.replaced, 1, "the process tab keeps its existing soft refresh");
});

test("label refresh after the names read only redraws when the visible directory changed", async () => {
  for (const [names, expected] of [[[], 0], [[["rocko", "Rocko"]], 1]]) {
    const uiState = { capsuleNames: new Map([["old", "Old"]]), selectedCapsuleId: "rocko", capsuleNamesError: false };
    if (names.length === 0) uiState.capsuleNames = new Map();
    const runtime = { capsuleNamesToken: null, disposed: false, capsuleNamesPromise: null };
    let redraws = 0;
    const refresh = vm.runInNewContext(`${declaration("refreshCapsuleNames")}\nrefreshCapsuleNames`, {
      uiState, runtime, readAuthorizedCapsuleNames: async () => new Map(names),
      capsuleDirectoryRouteVisible: () => true,
      capsuleDirectoryDisplaySignature: () => JSON.stringify([[...uiState.capsuleNames], uiState.capsuleNamesError]),
      refreshCapsuleDirectoryWorkspace: () => { redraws += 1; }
    });
    refresh({ watermark: { generation: "g", revision: 1, change_token: "a".repeat(64) } });
    await runtime.capsuleNamesPromise;
    assert.equal(redraws, expected);
  }
});

test("an async conversation mount hands focus back to a composer that lost it", () => {
  const start = source.indexOf("function renderConversationFoundation()");
  const body = source.slice(start, source.indexOf("\n}", start));
  assert.match(body, /priorPrompt\?\.id === "conversation-prompt"/);
  assert.ok(body.indexOf("composerFocus = ") < body.indexOf("replaceChildren(stack)"), "focus is read before the old composer is replaced");
  assert.ok(body.indexOf("mountConversationHandle(") < body.indexOf('querySelector("#conversation-prompt")'));
  assert.match(body, /prompt\.focus\(\{ preventScroll: true \}\)/);
});
