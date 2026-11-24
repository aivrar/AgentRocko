import assert from "node:assert/strict";
import test from "node:test";

import {
  createRequestLanes,
  createWorkOperationsWorkspaceRenderers,
  formatScheduleInterval,
  projectScheduleDirectory,
  recallHistoryHit,
  summarizeEvaluationEvidence,
  validateHistoryRecallDocument,
  validateHistorySearchPage,
  workerSoftwareName
} from "../../src/agent_rocko/ui/work-operations-workspaces.js";

test("worker titles resolve per-instance Comfy IDs without presenting their UUID as a software name", () => {
  const names=new Map([["omni.comfyui","ComfyUI"],["inference.llama-cpp","llama.cpp"]]);
  assert.equal(workerSoftwareName({component_id:"comfyui.1234-uuid"},names),"ComfyUI");
  assert.equal(workerSoftwareName({component_id:"inference.llama-cpp"},names),"llama.cpp");
  assert.equal(workerSoftwareName({component_id:"tts-engine"},names),"Speech engine");
  assert.equal(workerSoftwareName({component_id:"omni-minimax-music3"},names),"MiniMax Music 3");
  assert.equal(workerSoftwareName({component_id:"unknown_component"},names),"unknown component");
});

const session = (id) => ({
  schema_version: 1,
  service_id: "agent_rocko",
  build_id: "build-one",
  instance_id: "orchestrator-fabric",
  session_id: `session-${id}`
});

test("schedule repeat labels keep exact integer timing including very small or large intervals", () => {
  assert.equal(formatScheduleInterval(null), "One time");
  assert.equal(formatScheduleInterval("60000000000"), "1 minute");
  assert.equal(formatScheduleInterval("3660000000000"), "1 hour 1 minute");
  assert.equal(formatScheduleInterval("1000000001"), "1 second 1 nanosecond");
  assert.equal(formatScheduleInterval("1792700000000000001"), "20748 days 20 hours …");
  assert.throws(() => formatScheduleInterval(1792700000000000001), /exact positive/);
});

function graph() {
  return {
    schema_version: 1,
    graph_id: "agent-rocko",
    revision: 4,
    capsules: [{
      schema_version: 1, graph_id: "agent-rocko", capsule_id: "rocko",
      session: session("rocko"), capsule_kind: "master_orchestrator", origin: "system",
      parent_capsule_id: null, name: "Rocko", objective: "Coordinate", status: "active",
      isolation_level: "logical", revision: 1, created_at_ns: 1, updated_at_ns: 2,
      checkpoint_id: null, project_ids: [], capability_ids: [], can_create_children: true,
      max_descendant_depth: 4, model_route_ref: "worker"
    }],
    grants: [], teams: [],
    goals: [{
      schema_version: 1, graph_id: "agent-rocko", goal_id: "goal-one",
      owner_capsule_id: "rocko", parent_goal_id: null, objective: "Ship evidence",
      state: "active", acceptance_check_ids: [], created_at_ns: 1,
      deadline_at_ns: null, revision: 1
    }],
    schedules: [{
      schema_version: 1, graph_id: "agent-rocko", schedule_id: "schedule-one",
      owner_capsule_id: "rocko", goal_id: "goal-one", schedule_kind: "once",
      interval_ns: null, next_due_at_ns: 20, enabled: true, revision: 1
    }],
    mailboxes: [{
      schema_version: 1, session: session("rocko"), owner_agent_id: "rocko",
      revision: 0, next_sequence: 1, messages: []
    }],
    last_event_hash: "a".repeat(64)
  };
}

test("projects schedules against exact durable capsule and goal identities", () => {
  const value = projectScheduleDirectory(graph());
  assert.equal(value.revision, 4);
  assert.deepEqual(value.rows.map((row) => [row.owner_name, row.goal_objective]), [
    ["Rocko", "Ship evidence"]
  ]);
  const crossed = graph();
  crossed.schedules[0].graph_id = "other";
  assert.throws(() => projectScheduleDirectory(crossed), /identity is invalid/);
});

test("schedule ordering retains nanoseconds beyond JavaScript's safe integer range", () => {
  const value = graph(), base = value.schedules[0];
  value.schedules = [
    { ...base, schedule_id: "a-later", next_due_at_ns: "1792700000000000002" },
    { ...base, schedule_id: "z-earlier", next_due_at_ns: "1792700000000000001" }
  ];
  assert.deepEqual(projectScheduleDirectory(value).rows.map(row => row.schedule_id), ["z-earlier", "a-later"]);
  value.schedules[0].next_due_at_ns = Number(value.schedules[0].next_due_at_ns);
  assert.throws(() => projectScheduleDirectory(value), /exact positive nanosecond decimal/);
});

test("Schedules requests lossless timestamps and renders a real scheduled date", async () => {
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(" "); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(key, callback) { this.listeners[key] = callback; }
  }
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  const target = new Node("main"), calls = [], errors = [], value = graph();
  value.goals[0].deadline_at_ns = "1792700000000000010";
  value.schedules[0].next_due_at_ns = "1792700000000000001";
  try {
    const noop = () => {};
    const mount = createWorkOperationsWorkspaceRenderers({
      panel: () => target,
      operationsClient: { readSupplemental: noop, readHostResources: noop, readLogs: noop, searchLogs: noop },
      componentsClient: { firstRun: noop, state: noop, updates: noop },
      apiClient: { discover: noop },
      governanceClient: { selfModel: noop, implementationStatus: noop, selfBuildStatus: noop,
        searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop },
      makeIdentity: () => "schedule-view-test",
      applicationClient: { invoke: async path => {
        calls.push(path);
        assert.equal(new URL(path, "http://local/").searchParams.get("time_format"), "decimal");
        return value;
      } },
      reportError: (_context, error) => errors.push(error)
    }).schedules();
    await new Promise(resolve => setTimeout(resolve, 0));
    assert.deepEqual(errors, []);
    assert.equal(calls.length, 1);
    assert.ok(target.textContent.includes(new Date(1792700000000).toLocaleString()));
    assert.ok(target.textContent.includes("Ship evidence"));
    assert.ok(!target.textContent.includes("Schedule graph unavailable"));
    mount.dispose();
  } finally { globalThis.document = previousDocument; }
});

test("validates bounded receipt-bearing history pages and rejects duplicate coordinates", () => {
  const hit = {
    capsule_id: "rocko", stream_id: "stream-one", sequence: 1,
    event_type: "operation.completed", occurred_at_ns: 100,
    event_hash: "a".repeat(64), payload_sha256: "b".repeat(64),
    content_sha256: "c".repeat(64), receipt_sha256: "d".repeat(64),
    score_microunits: -900_000, excerpt: "Verified completion"
  };
  const page = { generation: 1, query_sha256: "e".repeat(64), hits: [hit], next_cursor: null, truncated: false };
  assert.equal(validateHistorySearchPage(page), page);
  assert.throws(() => validateHistorySearchPage({ ...page, hits: [hit, { ...hit }] }), /duplicate/);
  assert.throws(() => validateHistorySearchPage({
    ...page,
    hits: [{ ...hit, score_microunits: 0.5 }]
  }), /coordinates/);
});

test("recalls one exact search hit and rejects crossed canonical evidence", async () => {
  const hit = {
    capsule_id: "rocko", stream_id: "stream-one", sequence: 7,
    event_type: "operation.completed", occurred_at_ns: 100,
    event_hash: "a".repeat(64), payload_sha256: "b".repeat(64),
    content_sha256: "c".repeat(64), receipt_sha256: "d".repeat(64),
    score_microunits: 900_000, excerpt: "Verified completion"
  };
  const document = {
    capsule_id: hit.capsule_id, stream_id: hit.stream_id, sequence: hit.sequence,
    event_type: hit.event_type, event_hash: hit.event_hash,
    payload_sha256: hit.payload_sha256, content: "Exact verified completion evidence",
    content_sha256: hit.content_sha256, receipt_sha256: hit.receipt_sha256
  };
  const calls = [];
  const applicationClient = { invoke: async (path, options) => { calls.push({ path, options }); return document; } };
  assert.equal(await recallHistoryHit(applicationClient, hit), document);
  assert.equal(calls[0].path, "/history?action=recall&stream_id=stream-one&sequence=7");
  assert.deepEqual(calls[0].options, { signal: null });
  assert.throws(() => validateHistoryRecallDocument({ ...document, receipt_sha256: "e".repeat(64) }, hit), /crossed receipt_sha256/);
});

test("evaluation summary never turns evidence availability into a promotion claim", () => {
  // lf1 (slice 4): recent failures are the failures action's total for its span, never a count of loaded rows.
  assert.deepEqual(summarizeEvaluationEvidence({
    updates: { requirements: [{ id: "engine" }] },
    historyStatus: { ok: true },
    failures: { failures: { total: 3 }, records: [{ level: "ERROR" }] }
  }), {
    archive: "verified",
    updateRequirements: 1,
    recentFailureRecords: 3,
    recentFailureWords: "3",  // cut1: the count as the page says it (countWords), and with its span.
    recentFailureWordsDay: "3 in 24 hours",
    promotionClaim: "not inferred"
  });
  assert.equal(summarizeEvaluationEvidence({ updates: null, historyStatus: null, failures: null }).recentFailureRecords, null);
});

test("request lanes abort superseded reads and suppress stale acceptance", async () => {
  const errors = [];
  const lanes = createRequestLanes((context, error) => errors.push([context, error]));
  const accepted = [];
  let finishFirst;
  let finishSecond;
  let firstSignal;
  const first = lanes.run("read", "first", (signal) => {
    firstSignal = signal;
    return new Promise((resolve) => { finishFirst = resolve; });
  }, (value) => accepted.push(value));
  await Promise.resolve();
  const second = lanes.run("read", "second", () => new Promise((resolve) => {
    finishSecond = resolve;
  }), (value) => accepted.push(value));
  await Promise.resolve();
  assert.equal(firstSignal.aborted, true);
  finishFirst("stale");
  finishSecond("current");
  await Promise.all([first, second]);
  assert.deepEqual(accepted, ["current"]);
  assert.deepEqual(errors, []);
  assert.equal(lanes.suspend(), true);
  assert.equal(lanes.resume(), true);
  assert.equal(lanes.dispose(), true);
  assert.equal(lanes.dispose(), false);
});

test("factory exposes exactly the eight real Work and Operations renderers", () => {
  const noop = () => {};
  const renderers = createWorkOperationsWorkspaceRenderers({
    panel: noop,
    applicationClient: { invoke: noop },
    operationsClient: { readSupplemental: noop, readHostResources: noop, readLogs: noop, searchLogs: noop },
    componentsClient: { firstRun: noop, state: noop, updates: noop },
    apiClient: { discover: noop },
    governanceClient: {
      selfModel: noop, implementationStatus: noop, selfBuildStatus: noop,
      searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop
    },
    makeIdentity: () => "request-test"
  });
  assert.deepEqual(Object.keys(renderers), [
    "workers", "schedules", "history", "evaluate", "training", "respond", "govern", "logs"
  ]);
});

test("Govern checkpoints remain usable while self-awareness is pending or fails", async () => {
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; this.value = ""; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(key, callback) { this.listeners[key] = callback; }
  }
  const find = (node, predicate) => predicate(node) ? node : node.children.map(child => find(child, predicate)).find(Boolean);
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  const target = new Node("section"), errors = [], captured = [];
  let rejectInspection, resolveTools, lifecycle;
  const pending = new Promise((_resolve, reject) => { rejectInspection = reject; });
  const pendingTools=new Promise(resolve=>{resolveTools=resolve;});
  const noop = async () => ({});
  try {
    const renderers = createWorkOperationsWorkspaceRenderers({
      panel: () => target,
      applicationClient: { invoke: async (path, options) => {
        captured.push({ path, body: options.body });
        return { snapshot_id: `workspace-checkpoint:${"a".repeat(64)}`, snapshot_kind: "checkpoint",
          file_count: 1, total_bytes: 4, selected_paths: options.body.selected_paths };
      } },
      operationsClient: { readSupplemental: noop, readHostResources: noop, readLogs: noop, searchLogs: noop },
      componentsClient: { firstRun: noop, state: noop, updates: noop },
      apiClient: { discover: () => pendingTools },
      governanceClient: { selfModel: () => pending, implementationStatus: noop, selfBuildStatus: noop,
        searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop },
      makeIdentity: () => "request-test", reportError: (context, error) => errors.push([context, error.message])
    });
    lifecycle = renderers.govern();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(target.textContent, /Rocko source checkpoints/);
    assert.match(target.textContent, /Loading Rocko's tools/);
    assert.doesNotMatch(target.textContent,/Capability directory unavailable|No validated capability/);
    const paths = find(target, node => node.attributes["aria-label"] === "Source paths");
    paths.value = "src/module.py";
    find(target, node => node.tag === "button" && node.textContent === "Save checkpoint").listeners.click();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(captured, [{ path: "/workspaces/actions", body: { action: "checkpoint_capture", selected_paths: ["src/module.py"] } }]);
    assert.match(target.textContent, /Checkpoint saved/);
    rejectInspection(new Error("Source inspection timed out"));
    await new Promise(resolve => setImmediate(resolve));
    assert.match(target.textContent,/Loading Rocko's tools/,'independent inspection failure does not fail the pending tools read');
    resolveTools({schema_version:1,capabilities:[]});
    await new Promise(resolve=>setImmediate(resolve));
    assert.match(target.textContent, /Self-awareness unavailable/);
    assert.match(target.textContent, /Source inspection timed out/);
    assert.match(target.textContent, /Checkpoint saved/);
    assert.equal(paths.value, "src/module.py");
    assert.deepEqual(errors, [["Govern self-awareness", "Source inspection timed out"]]);
  } finally {
    lifecycle?.dispose();
    globalThis.document = previousDocument;
  }
});

test("Govern uses one current self-model without a separate full source scan", async () => {
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; this.value = ""; this.dataset = {}; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    insertBefore(child, before) { const index = this.children.indexOf(before); this.children.splice(index < 0 ? this.children.length : index, 0, child); }
    setAttribute(key, value) { this.attributes[key] = value; }
    removeAttribute(key) { delete this.attributes[key]; }
    addEventListener(key, callback) { this.listeners[key] = callback; }
  }
  const find = (node, predicate) => predicate(node) ? node : node.children.map(child => find(child, predicate)).find(Boolean);
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  const target = new Node("section"), errors = [], calls = [];
  const noop = async () => ({});
  let lifecycle, generation = 71;
  const model = () => ({
    identity: { build_id: "build-fixture" }, runtime: { model_harness_enabled: true },
    durable_state: { implementation: { ok: true, generation, files: 13 },
      self_build: { available: generation === 71, candidate_only: true },
      application_services: { domains: [] } }
  });
  try {
    const renderers = createWorkOperationsWorkspaceRenderers({
      panel: () => target,
      applicationClient: { invoke: noop },
      operationsClient: { readSupplemental: noop, readHostResources: noop, readLogs: noop, searchLogs: noop },
      componentsClient: { firstRun: noop, state: noop, updates: noop },
      apiClient: { discover: async () => ({ schema_version: 1, capabilities: [] }) },
      governanceClient: {
        selfModel: async ({ signal }) => { assert.equal(signal.aborted, false); calls.push("self"); return model(); },
        implementationStatus: async () => { calls.push("duplicate-integrity"); return { ok: false, generation: 999 }; },
        selfBuildStatus: async () => { calls.push("full-source-scan"); return new Promise(() => {}); },
        searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop
      },
      makeIdentity: () => "request-test", reportError: (context, error) => errors.push([context, error.message])
    });
    lifecycle = renderers.govern();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(calls, ["self"]);
    assert.match(target.textContent, /Implementation integrityverified/);
    assert.match(target.textContent, /Implementation generation71/);
    assert.match(target.textContent, /Self-update controlsavailable/);
    assert.match(target.textContent, /Check a missing capability/);
    assert.match(target.textContent, /Rocko source checkpoints/);
    generation = 72;
    find(target, node => node.tag === "button" && node.textContent === "Refresh tools").listeners.click();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(calls, ["self", "self"]);
    assert.match(target.textContent, /Implementation generation72/);
    assert.match(target.textContent, /Self-update controlsunavailable/);
    assert.doesNotMatch(target.textContent, /Implementation generation71/);
    assert.deepEqual(errors, []);
  } finally {
    lifecycle?.dispose();
    globalThis.document = previousDocument;
  }
});
