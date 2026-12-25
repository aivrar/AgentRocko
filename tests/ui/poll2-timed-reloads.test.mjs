// poll2: a read made because a timer fired carries the poll marker, when the server treats that read as a poll; the
// same read for a person's action does not. Every timed product-state read publishes a new snapshot, and the open
// page's onProductState reloads on it (about every 11 s). Only the publication of a timed read's own result says
// polled (Q1); the page's first load, its replay in a lazy mount (Q2), its Refresh and the tab's return (Q3) are a
// person's reads. Not marked (Q4): reads the server never samples (components state and updates, the history refresh
// that rebuilds the archives) and the routing check: a mark there would only split them from a person's same read.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { OperationsClient } from "../../src/agent_rocko/ui/operations-client.js";
import { ComponentsClient } from "../../src/agent_rocko/ui/components-client.js";
import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";
import { ProductStateClient } from "../../src/agent_rocko/ui/product-state-client.js";
import { createWorkOperationsWorkspaceRenderers } from "../../src/agent_rocko/ui/work-operations-workspaces.js";

const UI = new URL("../../src/agent_rocko/ui/", import.meta.url);
const source = (name) => readFileSync(new URL(name, UI), "utf8");
const settle = () => new Promise((done) => setImmediate(done));
const app = source("app.js");
const declaration = (name) => {
  const at = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(app).index;
  return app.slice(at, app.indexOf("\n}", at) + 2);
};

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child?.textContent ?? "").join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}
const find = (node, predicate) => predicate(node) ? node
  : node.children.filter((child) => child instanceof Node).map((child) => find(child, predicate)).find(Boolean);

// The real Work renderers on reads that never answer; each read is recorded as [path, marked].
function workPage() {
  const asked = [];
  const never = (name) => (...args) => {
    const options = args.find((arg) => arg && typeof arg === "object" && "signal" in arg) || {};
    asked.push([name, options.poll === true]);
    return new Promise(() => {});
  };
  const target = new Node("section");
  const deps = {
    panel: () => target,
    applicationClient: { invoke: (path, options) => never(path.split("&")[0])(options) },
    operationsClient: { readSupplemental: never("supplemental"), readHostResources: never("host"),
      readLogs: never("logs"), searchLogs: never("searchLogs") },
    componentsClient: { firstRun: never("firstRun"), state: never("state"), updates: never("updates") },
    apiClient: { discover: never("discover") },
    governanceClient: Object.fromEntries(["selfModel", "implementationStatus", "selfBuildStatus",
      "searchImplementation", "qualifiedSkills", "donorFeatureDispositions", "selfBuild"].map((name) => [name, never(name)])),
    makeIdentity: () => "request-test"
  };
  return { asked, target, deps };
}

function withDocument(run) {
  return async () => {
    const previousDocument = globalThis.document;
    globalThis.document = { createElement: (tag) => new Node(tag), hidden: false };
    try { await run(); } finally { globalThis.document = previousDocument; }
  };
}

function snapshot() {
  const section = { provider_id: "orchestrator-graph", items: [], omitted_item_count: 0, health: {}, watermark: {},
    page: { after_item_id: null, next_item_id: null, requested_limit: 25, has_more: false } };
  return { schema_version: 1, collection: { started_at_ns: 1, completed_at_ns: 2, cross_provider_atomic: false },
    health: {},
    operations: { provider_id: "product-operation-directory",
      page: { after_operation_id: null, next_operation_id: null, has_more: false, requested_limit: 25 },
      operations: [], omitted_item_count: 0,
      health: { provider_id: "product-operation-directory", state: "available", freshness: "fresh",
        completeness: "complete", observed_at_ns: 1, safe_error_code: null },
      watermark: { provider_id: "product-operation-directory", page: { after: null, next: null, has_more: false },
        generation: "directory-generation", revision: 0, sequence: null, change_token: null, items: [] } },
    artifacts: { provider_id: "product-artifact-store", page: { requested_limit: 25 }, artifacts: [] },
    supplemental: { "orchestrator-graph": section }, vector_watermark: { providers: [] } };
}

test("the clients forward the marker only when asked; reads the server never samples take none", async () => {
  const asked = [];
  const applicationClient = { async invoke(path, options) { asked.push(options.poll); throw new Error("not read here"); },
    async stream() { throw new Error("not streamed here"); } };
  const operations = new OperationsClient(applicationClient);
  const components = new ComponentsClient(applicationClient);
  const reads = [(poll) => operations.readSupplemental("private-workers", poll ? { poll } : {}),
    (poll) => operations.readHostResources(poll ? { poll } : {}),
    (poll) => operations.readInbox("writer-one", poll ? { poll } : {}),
    (poll) => components.firstRun(poll ? { poll } : {})];
  for (const read of reads) {
    await read(true).catch(() => {});
    await read(false).catch(() => {});
  }
  assert.deepEqual(asked, reads.flatMap(() => [true, false]));
  asked.length = 0;
  await components.state({ poll: true }).catch(() => {});
  await components.updates({ poll: true }).catch(() => {});
  assert.deepEqual(asked, [undefined, undefined], "components state and updates: never polls on the server");
  // The transcript read forwards it; the activity watch's follow-up (the one call with activityGuard) asks for it.
  asked.length = 0;
  const conversation = new ConversationClient({ applicationClient });
  const handle = { capsule: { capsuleId: "owner", sessionId: "session-owner" } };
  await conversation._readTranscript(handle, { timeoutMs: 10000, poll: true }, null).catch(() => {});
  await conversation._readTranscript(handle, {}, null).catch(() => {});
  assert.deepEqual(asked, [true, undefined]);
  assert.match(source("conversation-client.js"),
    /handle, activityGuard === null \? \{\} : \{ timeoutMs: 10000, poll: true \}, signal/);
});

test("each Work page reload a timed snapshot causes is marked; first load, Refresh and the tab's return are not",
  withDocument(async () => {
    const { asked, target, deps } = workPage();
    const renderers = createWorkOperationsWorkspaceRenderers(deps);
    const expected = {  // [path, marked when a timed snapshot reloads it]
      workers: [["supplemental", true]], schedules: [["/orchestrators?action=snapshot", true]],
      evaluate: [["updates", false], ["/history?action=refresh", false], ["searchLogs", true]],
      training: [["firstRun", true], ["state", false]],
      respond: [["host", true], ["supplemental", true], ["searchLogs", true]]
    };
    for (const [name, reads] of Object.entries(expected)) {
      asked.length = 0;
      const mount = renderers[name]();
      await settle();
      // Workers ask for the software names once, at the first load (a person's): not a timed read.
      const first = asked.filter(([path]) => path !== "firstRun" || name === "training");
      assert.deepEqual(first, reads.map(([path]) => [path, false]), `${name}: the first load is a person's`);
      const round = async (act) => { asked.length = 0; act(); await settle(); return asked; };
      assert.deepEqual(await round(() => mount.onProductState({ polled: true })), reads, name);
      assert.deepEqual(await round(() => mount.onProductState({ polled: false })), reads.map(([path]) => [path, false]),
        `${name}: a snapshot from a person's refresh`);
      assert.deepEqual(await round(() => { mount.suspend(); mount.resume(); }), reads.map(([path]) => [path, false]),
        `${name}: the tab's return is a person coming back`);
      const refresh = find(target, (node) => node.tag === "button" && /Refresh/.test(node.textContent));
      assert.ok(refresh, `${name}: its Refresh button`);
      assert.deepEqual(await round(() => refresh.listeners.click({ type: "click" })), reads.map(([path]) => [path, false]),
        `${name}: Refresh (given its click event) is a person's read`);
      mount.dispose();
    }
  }));

test("Q1: only a timed read's own publication says polled; a person's Check connection from the error state is not",
  withDocument(async () => {
    let timer = null, fail = false;
    const client = new ProductStateClient({
      async invoke() { throw new Error("not read here"); },
      async stream(path, options) {
        if (fail) throw new Error("connection lost");
        options.onEvent({ sequence: 1, eventType: "product_state.snapshot", data: snapshot() });
        return { result: {}, eventCount: 2 };
      }
    }, { visibilitySource: null, schedulerFactory: (task) => {
      timer = task;
      return { start() {}, suspend() {}, resume() {}, dispose() {} };
    } });
    const { asked, deps } = workPage();
    const mount = createWorkOperationsWorkspaceRenderers(deps).schedules();
    const published = [];
    client.subscribe((state) => state, (state) => { published.push([state.status, state.polled]);
      mount.onProductState(state); }, { emitCurrent: false });
    await timer();  // The timer's read: its own result is the one publication that says polled.
    fail = true;
    await timer().catch(() => {});  // The next timed read fails: refreshing, then error, both false.
    fail = false;
    await client.refresh();  // The person's Check connection: refreshing and its result, both false.
    await settle();
    assert.deepEqual(published, [["loading", false], ["ready", true], ["refreshing", false], ["error", false],
      ["refreshing", false], ["ready", false]]);
    assert.deepEqual(asked.map(([, marked]) => marked), [false, false, true, false, false, false, false],
      "the first load, then one reload per publication: only the timed result's reload is marked");
    mount.dispose();
    client.dispose();
  }));

test("Q2: a lazy mount's replay of the snapshot that came while it loaded is the first load: unmarked",
  withDocument(async () => {
    const { asked, deps } = workPage();
    let loaded;
    const module = new Promise((resolve) => { loaded = resolve; });
    const lazy = vm.runInNewContext(["workspaceMount", "lazyWorkspaceFactory"].map(declaration).join("\n") +
      "\nlazyWorkspaceFactory", {
      element: (tag) => new Node(tag), document: globalThis.document, runtime: { disposed: false },
      reportBrowserError(where, error) { throw error; }, rerenderCurrentWorkspace() {} });
    const factory = lazy(() => module, "createWorkOperationsWorkspaceRenderers", deps, ["schedules"]);
    const mount = factory.schedules();
    mount.onProductState({ polled: true, status: "ready" }, null, { snapshotChanged: true });  // While importing.
    loaded({ createWorkOperationsWorkspaceRenderers });
    await settle();
    assert.deepEqual(asked, [["/orchestrators?action=snapshot", false], ["/orchestrators?action=snapshot", false]],
      "the first load and the replay: both a person's");
    asked.length = 0;
    mount.onProductState({ polled: true, status: "ready" }, null, { snapshotChanged: true });  // Once mounted: timed.
    await settle();
    assert.deepEqual(asked, [["/orchestrators?action=snapshot", true]]);
    mount.dispose();
  }));

test("app.js: Observe and Inbox reload with the publication's own kind; the names read follows the directory read",
  async () => {
    // Observe and Inbox live inside app.js with the page's whole state and drawing around them (uiState, elements,
    // the draw helpers), which no harness here builds; their wiring is checked by its text.
    const body = (start, end) => app.slice(app.indexOf(start), app.indexOf(end, app.indexOf(start)));
    const observe = body("function renderOperationsObserve(", "\nfunction humanizeToken(");
    assert.match(observe, /function refresh\(\{ replaceActive = false, poll = false \} = \{\}\)/);
    assert.match(observe, /readSupplemental\(providerId, \{\s+limit: 25,\s+signal: controller\.signal,\s+poll: poll === true\s+\}\)/);
    assert.match(observe, /readHostResources\(\{ signal: controller\.signal, poll: poll === true \}\)/);
    assert.match(observe, /resume\(\) \{\s+if \(!mounted \|\| !suspended\) return;\s+suspended = false;\s+refresh\(\);/);
    assert.match(observe, /onProductState\(state\) \{\s+if \(!mounted \|\| suspended\) return;\s+refresh\(\{ poll: state\?\.polled === true \}\);/);
    const inbox = body("function renderWorkInbox(", "\nconst MAX_VISIBLE_PLAN_BLOCKERS");
    assert.match(inbox, /readInbox\(capsuleId, \{[^}]*signal: controller\.signal,\s+poll: poll === true\s+\}\)/);
    assert.match(inbox, /resume\(\) \{\s+if \(!mounted \|\| !suspended\) return;\s+suspended = false;\s+readPage\(\);/);
    assert.match(inbox, /onProductState\(state\) \{[^}]*readPage\(\{ poll: state\?\.polled === true \}\);/);
    assert.match(inbox, /refresh: \(\) => readPage\(\{ replaceActive: true \}\)/, "Refresh stays a person's read");
    assert.doesNotMatch(app, /routingPreflight\.check\(\{/, "the routing check takes no mark");
    assert.match(app,
      /"\/orchestrators\?action=snapshot&view=directory&time_format=decimal", \{readOnly:true, timeoutMs:15000, poll: poll === true\}/);
    // The directory gives the names read its own kind (run as poll1 runs it).
    const names = [];
    const uiState = { capsules: [], capsuleNames: new Map(), selectedCapsuleId: null, masterCapsuleId: null,
      capsuleDirectory: { status: "idle", error: false, truncated: false } };
    const runtime = { capsuleRefreshEpoch: 0, capsuleDirectoryToken: null, capsuleNamesToken: null, disposed: false };
    const directory = vm.runInNewContext(["isOrchestratorCapsule", "capsuleDirectorySourceToken", "refreshCapsuleNames",
      "refreshCapsuleDirectory"].map(declaration).join("\n") + "\nrefreshCapsuleDirectory", {
      runtime, uiState, WORK_VIEW_LIMITS: { maxCapsules: 256, maxCapsuleContinuationPages: 8 },
      capsuleDirectoryDisplaySignature: () => JSON.stringify(uiState), capsuleDirectoryRouteVisible: () => false,
      refreshCapsuleDirectoryWorkspace() {}, async readAuthorizedCapsuleNames(poll) { names.push(poll); return new Map(); },
      recordFeedback() {}, applicationClient: {} });
    const section = (revision) => ({ items: [{ entity_kind: "capsule", capsule_id: "a", capsule_kind: "sub_orchestrator" }],
      page: { has_more: false, next_item_id: null }, omitted_item_count: 0,
      health: { state: "available", freshness: "fresh" }, watermark: { generation: "g", revision, change_token: "x" } });
    await directory({ supplemental: { "orchestrator-graph": section(1) } }, { poll: true });
    await directory({ supplemental: { "orchestrator-graph": section(2) } });
    assert.deepEqual(names, [true, false]);
  });
