import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import {
  collectSelectedArtifactReferences,
  createOrchestratorViewRequestGroup,
  createOrchestratorWorkspaceRenderers,
  loadOrchestratorRouting,
  operationIdsFromCanvasDirectory,
  orchestratorRoutingAvailability,
  projectSelectedOrchestrator,
  validateOrchestratorGraphSnapshot
} from "../../src/agent_rocko/ui/orchestrator-workspaces.js";

// Exercise the real shell's lazy-mount lifecycle around the public renderer.
const shellSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function shellDeclaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(shellSource);
  assert.ok(match, `missing shell function ${name}`);
  const end = shellSource.indexOf("\n}", match.index);
  assert.ok(end > match.index);
  return shellSource.slice(match.index, end + 2);
}

function routingCapabilityCatalog(capabilities = []) {
  return { capabilities };
}

function availableRoutingCapability() {
  return {
    capability_id: "harness.chat",
    authorized: false,
    status: {
      availability: "available",
      lifecycle_state: "ready",
      accepts_requests: true,
      reason: "Canonical harness routing is ready"
    }
  };
}

function availableOrchestratorsReadCapability(overrides = {}) {
  const statusOverrides = overrides.status ?? {};
  return {
    capability_id: "orchestrators.read",
    authorized: true,
    ...overrides,
    status: {
      availability: "available",
      lifecycle_state: "ready",
      accepts_requests: true,
      reason: "Orchestrator reads are ready",
      ...statusOverrides
    }
  };
}

function declaredUnboundRoutingCapability(overrides = {}) {
  const statusOverrides = overrides.status ?? {};
  return {
    capability_id: "harness.chat",
    authorized: false,
    ...overrides,
    status: {
      availability: "unavailable",
      lifecycle_state: "not_installed",
      accepts_requests: false,
      reason: "Capability contract is declared but has no runtime binding",
      ...statusOverrides
    }
  };
}

const SESSION = Object.freeze({
  schema_version: 1,
  service_id: "agent_rocko",
  build_id: "build-one",
  instance_id: "orchestrator-fabric",
  session_id: "session-child"
});

function capsule(id, overrides = {}) {
  return {
    schema_version: 1,
    graph_id: "agent-rocko",
    capsule_id: id,
    session: { ...SESSION, session_id: `session-${id}` },
    capsule_kind: id === "rocko" ? "master_orchestrator" : "sub_orchestrator",
    origin: id === "rocko" ? "system" : "user",
    parent_capsule_id: id === "rocko" ? null : "rocko",
    name: id === "rocko" ? "Rocko" : "Research lead",
    objective: `Objective for ${id}`,
    status: "active",
    isolation_level: "logical",
    revision: 2,
    created_at_ns: 1_700_000_000_000_000_000,
    updated_at_ns: 1_700_000_000_100_000_000,
    checkpoint_id: null,
    project_ids: ["project-one"],
    capability_ids: ["artifacts.read", "orchestrators.read"],
    can_create_children: true,
    max_descendant_depth: 4,
    model_route_ref: "worker",
    ...overrides
  };
}

function mailbox(id) {
  return {
    schema_version: 1,
    session: { ...SESSION, session_id: `session-${id}` },
    owner_agent_id: id,
    revision: 0,
    next_sequence: 1,
    messages: []
  };
}

function graph() {
  return {
    schema_version: 1,
    graph_id: "agent-rocko",
    revision: 9,
    capsules: [
      capsule("rocko"),
      capsule("research"),
      capsule("worker-one", {
        capsule_kind: "worker",
        origin: "delegated",
        parent_capsule_id: "research",
        name: "Worker one",
        can_create_children: false,
        max_descendant_depth: 0,
        model_route_ref: null
      })
    ],
    grants: [{
      schema_version: 1,
      graph_id: "agent-rocko",
      grant_id: "grant-one",
      subject_capsule_id: "research",
      grantee_kind: "user",
      grantee_id: "user",
      scope_kind: "capsule",
      scope_id: "research",
      permissions: ["read_content", "receive_summary"],
      created_at_ns: 1_700_000_000_000_000_000,
      expires_at_ns: null,
      revoked_at_ns: null,
      revision: 0
    }],
    teams: [{
      schema_version: 1,
      graph_id: "agent-rocko",
      team_id: "research-team",
      name: "Research team",
      coordinator_capsule_id: "research",
      member_capsule_ids: ["research", "worker-one"],
      project_ids: ["project-one"],
      revision: 3
    }],
    goals: [{
      schema_version: 1,
      graph_id: "agent-rocko",
      goal_id: "goal-one",
      owner_capsule_id: "research",
      parent_goal_id: null,
      objective: "Produce checked evidence",
      state: "active",
      acceptance_check_ids: ["check-one"],
      created_at_ns: 1_700_000_000_000_000_000,
      deadline_at_ns: null,
      revision: 1
    }],
    schedules: [{
      schema_version: 1,
      graph_id: "agent-rocko",
      schedule_id: "schedule-one",
      owner_capsule_id: "research",
      goal_id: "goal-one",
      schedule_kind: "once",
      interval_ns: null,
      next_due_at_ns: "1800000000000000000",
      enabled: true,
      revision: 1
    }],
    mailboxes: [mailbox("rocko"), mailbox("research"), mailbox("worker-one")],
    last_event_hash: "a".repeat(64)
  };
}

test("validates and projects only the selected durable orchestrator relationships", () => {
  const value = graph();
  assert.equal(validateOrchestratorGraphSnapshot(value), value);
  const projection = projectSelectedOrchestrator(value, "research");
  assert.equal(projection.capsule.name, "Research lead");
  assert.equal(projection.parent.capsule_id, "rocko");
  assert.deepEqual(projection.children.map((item) => item.capsule_id), ["worker-one"]);
  assert.deepEqual(projection.teams.map((item) => item.team_id), ["research-team"]);
  assert.deepEqual(projection.goals.map((item) => item.goal_id), ["goal-one"]);
  assert.deepEqual(projection.schedules.map((item) => item.schedule_id), ["schedule-one"]);
  assert.deepEqual(projection.grants.map((item) => item.grant_id), ["grant-one"]);
  assert.equal(projection.graphEventHash, "a".repeat(64));
});

test("directory metadata preserves navigation without accepting mailbox bodies", () => {
  const full = graph();
  const directory = {...full, view: "directory", mailboxes: full.mailboxes.map(({messages, ...mailbox}) => ({...mailbox, message_count: messages.length}))};
  assert.deepEqual(projectSelectedOrchestrator(directory, "research"), projectSelectedOrchestrator(full, "research"));
  for (const allowed of [true, false]) {
    assert.equal(validateOrchestratorGraphSnapshot({...directory, full_content_visible: allowed}).full_content_visible, allowed);
  }
  assert.throws(() => validateOrchestratorGraphSnapshot({...directory, full_content_visible: 1}));
  for (const message_count of [-1, 129, 1.5, "0", null]) {
    assert.throws(() => validateOrchestratorGraphSnapshot({...directory, mailboxes: [{...directory.mailboxes[0], message_count}, ...directory.mailboxes.slice(1)]}));
  }
  assert.throws(() => validateOrchestratorGraphSnapshot({...directory, mailboxes: full.mailboxes}));
  assert.throws(() => validateOrchestratorGraphSnapshot({...directory, view: "unknown"}));
});

test("rejects crossed graph identities and selected capsules that do not exist", () => {
  const crossed = graph();
  crossed.capsules[1].graph_id = "another-graph";
  assert.throws(() => validateOrchestratorGraphSnapshot(crossed), /identity is invalid/);
  assert.throws(
    () => projectSelectedOrchestrator(graph(), "missing"),
    (error) => error.code === "orchestrator_workspace.capsule_missing"
  );
});

test("derives operation and artifact identities only from selected Canvas and Inbox evidence", () => {
  const operations = operationIdsFromCanvasDirectory({
    summaries: [
      { operation_id: "operation-two" },
      { operation_id: null },
      { operation_id: "operation-one" },
      { operation_id: "operation-two" }
    ]
  });
  assert.deepEqual(operations, { items: ["operation-one", "operation-two"], omitted: 0 });

  const native = `sha256:${"b".repeat(64)}`;
  const references = collectSelectedArtifactReferences({
    canvasSnapshots: [{
      canvas_id: "canvas-one",
      nodes: [
        { node_kind: "artifact", reference_id: native, node_id: "node-one", label: "Result" },
        { node_kind: "note", reference_id: null, node_id: "note-one", label: "Note" }
      ]
    }],
    inbox: {
      messages: [{
        message_id: "message-one",
        message_type: "evidence",
        artifact_refs: [
          { artifact_id: native },
          { artifact_id: "donor-artifact-one" }
        ]
      }]
    }
  });
  assert.deepEqual(references.items.map((item) => [item.artifactId, item.native]), [
    ["donor-artifact-one", false],
    [native, true]
  ]);
  assert.equal(references.items[1].sources.length, 2);
});

test("request lanes abort superseded work and suppress stale completions", async () => {
  const reports = [];
  const group = createOrchestratorViewRequestGroup((context, error) => reports.push([context, error]));
  const signals = [];
  const completions = [];
  let finishFirst;
  let finishSecond;
  const first = group.run("detail", "first", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { finishFirst = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  const second = group.run("detail", "second", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { finishSecond = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  assert.equal(signals[0].aborted, true);
  assert.equal(signals[1].aborted, false);
  finishFirst("stale");
  finishSecond("current");
  await Promise.all([first, second]);
  assert.deepEqual(completions, ["current"]);
  assert.deepEqual(reports, []);

  let finishSuspended;
  const pending = group.run("base", "suspend", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { finishSuspended = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  assert.equal(group.suspend(), true);
  assert.equal(signals.at(-1).aborted, true);
  finishSuspended("hidden");
  await pending;
  assert.equal(group.resume(), true);
  assert.equal(group.dispose(), true);
  assert.equal(group.dispose(), false);
  assert.deepEqual(completions, ["current"]);
});

test("uncomposed harness discovery makes zero orchestrator routing calls", async () => {
  const signal = new AbortController().signal;
  const discoveryCalls = [];
  let routingCalls = 0;
  const result = await loadOrchestratorRouting({
    async discover(options) {
      discoveryCalls.push(options);
      return routingCapabilityCatalog();
    }
  }, {
    async invoke() {
      routingCalls += 1;
      throw new Error("routing transport must remain untouched");
    }
  }, "research", signal);

  assert.equal(result.available, false);
  assert.match(result.reason, /optional model harness is not composed/);
  assert.equal(routingCalls, 0);
  assert.deepEqual(discoveryCalls, [{ includeUnavailable: true, signal }]);
});

test("exact declared-unbound harness discovery makes zero orchestrator routing calls", async () => {
  let routingCalls = 0;
  const result = await loadOrchestratorRouting({
    discover: async () => routingCapabilityCatalog([declaredUnboundRoutingCapability()])
  }, {
    async invoke() {
      routingCalls += 1;
      throw new Error("routing transport must remain untouched");
    }
  }, "research");

  assert.equal(result.available, false);
  assert.match(result.reason, /optional model harness is not composed/);
  assert.equal(routingCalls, 0);
  assert.equal(orchestratorRoutingAvailability(routingCapabilityCatalog([
    declaredUnboundRoutingCapability({ authorized: true })
  ])).available, false);
});

test("declared-unbound harness near misses fail closed", () => {
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      declaredUnboundRoutingCapability({
        status: { reason: "Capability binding is temporarily unavailable" }
      })
    ])),
    /temporarily unavailable/
  );
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      declaredUnboundRoutingCapability({ status: { lifecycle_state: "ready" } })
    ])),
    /no runtime binding/
  );
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      declaredUnboundRoutingCapability({ status: { accepts_requests: true } })
    ])),
    /no runtime binding/
  );
});

test("strict available harness discovery performs one exact routing read", async () => {
  const calls = [];
  const signal = new AbortController().signal;
  const value = { status: "bound", policy_sha256: "a".repeat(64) };
  const result = await loadOrchestratorRouting({
    discover: async () => routingCapabilityCatalog([
      availableRoutingCapability(),
      availableOrchestratorsReadCapability()
    ])
  }, {
    async invoke(path, options) {
      calls.push({ path, options });
      return value;
    }
  }, "research", signal);

  assert.equal(result.available, true);
  assert.equal(result.value, value);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/orchestrators?action=routing&capsule_id=research");
  assert.deepEqual(calls[0].options, { method: "GET", signal });
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([{
      capability_id: "harness.chat",
      authorized: true,
      status: { availability: "available" }
    }])),
    /status is invalid/
  );
});

test("ready routing requires the actual orchestrators.read capability and authorization", () => {
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      availableRoutingCapability()
    ])),
    /orchestrators\.read discovery is invalid/
  );
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      availableRoutingCapability(),
      availableOrchestratorsReadCapability({ authorized: false })
    ])),
    /Orchestrator reads are ready/
  );
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      availableRoutingCapability(),
      availableOrchestratorsReadCapability({ status: { accepts_requests: false } })
    ])),
    /Orchestrator reads are ready/
  );
  const harness = availableRoutingCapability();
  assert.throws(
    () => orchestratorRoutingAvailability(routingCapabilityCatalog([
      { ...harness, status: { ...harness.status, lifecycle_state: "installed" } },
      availableOrchestratorsReadCapability()
    ])),
    /Canonical harness routing is ready/
  );
});

test("factory requires explicit real clients and exposes exactly six renderers", () => {
  const noop = () => {};
  const dependencies = {
    panel: noop,
    getSelectedCapsuleId: () => "research",
    applicationClient: { invoke: noop },
    apiClient: { discover: noop },
    orchestratorClient: { resolveCapsule: noop, listOperations: noop },
    conversationClient: { open: noop, state: noop, subscribe: noop },
    canvasClient: { directory: noop, snapshot: noop },
    operationsClient: { readOperation: noop, readInbox: noop, readLogs: noop },
    governanceClient: { manageOrchestrator: noop },
    makeIdentity: () => "command-test",
    artifactClient: { readDetail: noop },
    productStateClient: { subscribe: noop }
  };
  const renderers = createOrchestratorWorkspaceRenderers(dependencies);
  assert.deepEqual(Object.keys(renderers), ["process", "team", "context", "artifacts", "evidence", "manage"]);
  Object.values(renderers).forEach((renderer) => assert.equal(typeof renderer, "function"));
  assert.throws(
    () => createOrchestratorWorkspaceRenderers({ ...dependencies, artifactClient: {} }),
    /artifactClient must expose readDetail/
  );
});

class FakeNode {
  showModal() { this.isConnected = true; this.open = true; }
  remove() { this.isConnected = false; }
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.className = "";
    this.dataset = {};
    this.attributes = new Map();
    this.children = [];
    this.listeners = new Map();
    this._text = "";
    this.value = "";
    this.disabled = false;
  }

  set textContent(value) {
    this._text = String(value ?? "");
    this.children = [];
  }

  get textContent() {
    return this._text + this.children.map((child) => child.textContent ?? String(child)).join("");
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this._text = "";
    this.children = [...children];
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  addEventListener(name, listener) {
    this.listeners.set(name, listener);
  }

  contains(value) {
    return value === this || this.children.some((child) => child?.contains?.(value));
  }

  querySelectorAll(selector) {
    const result = [];
    for (const child of this.children) {
      if (selector === "[data-focus-key]" && child?.dataset?.focusKey) result.push(child);
      if (selector === '[data-product-truth="orchestrator"]' && child?.dataset?.productTruth === "orchestrator") result.push(child);
      result.push(...(child?.querySelectorAll?.(selector) ?? []));
    }
    return result;
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }

  focus() {}
}

test("Team renderer mounts exact selected-capsule ownership and Inbox truth", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = {
    activeElement: null,
    createElement: (tagName) => new FakeNode(tagName)
  };
  try {
    const root = new FakeNode("main");
    const teamGraph = graph();
    teamGraph.capsules.push(...Array.from({ length: 25 }, (_, index) => capsule(`child-${String(index).padStart(2, '0')}`, {
      capsule_kind: 'reviewer', parent_capsule_id: 'research', name: `Reviewer ${index}`
    })), capsule('unrelated-worker', { capsule_kind: 'worker', name: 'Unrelated worker' }));
    teamGraph.mailboxes = teamGraph.capsules.map(item => mailbox(item.capsule_id));
    const memoryReads = [];
    const lookup = predicate => {
      const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean);
      return visit(root);
    };
    const byLabel = label => lookup(node => node.attributes.get('aria-label') === label);
    const byText = text => lookup(node => node.tagName === 'BUTTON' && node.textContent === text);
    const click = node => node.listeners.get('click')();
    const flush = () => new Promise(resolve => setImmediate(resolve));
    const inbox = {
      schema_version: 1,
      capsule_id: "research",
      mailbox_revision: 4,
      next_sequence: 2,
      page: {
        before_sequence: null,
        next_before_sequence: null,
        has_older: false,
        requested_limit: 50
      },
      messages: [{
        schema_version: 1,
        message_id: "message-one",
        sender_agent_id: "rocko",
        recipient_agent_id: "research",
        message_type: "assignment",
        visibility: "read",
        state: "delivered",
        sequence: 1,
        created_at_ms: 1_700_000_000_000,
        deadline_at_ms: null,
        payload: { objective: "Inspect the evidence" },
        artifact_refs: []
      }]
    };
    const renderers = createOrchestratorWorkspaceRenderers({
      panel: () => root,
      getSelectedCapsuleId: () => "research",
      applicationClient: { invoke: async (path, options = {}) => {
        assert.notEqual(options.method, 'POST', 'Memory browsing must not create grants or change records');
        if (!path.startsWith('/history?')) return teamGraph;
        const params = new URL(path, 'http://localhost').searchParams; memoryReads.push(params.get('capsule_id'));
        if (params.get('capsule_id') === 'child-00') throw new Error('Read access denied for child-00');
        return { schema_version: 1, capsule_id: params.get('capsule_id'), instruction_authority: false, hits: [], next_after_id: null };
      } },
      apiClient: {
        discover: async () => routingCapabilityCatalog([availableRoutingCapability()])
      },
      orchestratorClient: {
        listOperations: async () => ({ operations: [], nextCursor: null }),
        resolveCapsule: async () => ({
          capsuleId: "research",
          sessionId: "session-research",
          capsuleKind: "sub_orchestrator",
          status: "active",
          revision: 2,
          name: "Research lead",
          projectIds: ["project-one"]
        })
      },
      conversationClient: { open: async () => null, state: () => null, subscribe: () => () => {} },
      canvasClient: { directory: async () => ({ summaries: [], truncated: false }), snapshot: async () => ({}) },
      operationsClient: {
        readOperation: async () => ({}),
        readInbox: async () => inbox,
        readLogs: async () => ({ state: "available", records: [] })
      },
      governanceClient: { manageOrchestrator: async () => ({ ok: true }) },
      makeIdentity: (prefix) => `${prefix}-test`,
      artifactClient: { readDetail: async () => ({}) },
      productStateClient: {
        subscribe(_selector, listener) {
          listener({ state: "idle", label: "idle / unknown", capsule: null, updatedAtMs: null });
          return () => true;
        }
      }
    });
    const mount = renderers.team();
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(root.textContent, /Research lead Team/);
    assert.match(root.textContent, /Worker one/);
    assert.match(root.textContent, /Research team/);
    assert.match(root.textContent, /assignment #1/);
    assert.match(root.textContent, /Message details/);
    assert.match(root.textContent, /1–12 of 26 agents/);
    assert.equal(byLabel('Memory for unrelated-worker'), undefined);
    assert.equal(byLabel('Memory for child-24'), undefined);
    click(byText('Next agents')); click(byText('Next agents'));
    assert.match(root.textContent, /25–26 of 26 agents/);
    assert.ok(byLabel('Memory for child-24'));
    const search = byLabel('Search team'); search.value = 'worker-one';
    lookup(node => node.tagName === 'FORM' && node.children.includes(search)).listeners.get('submit')({ preventDefault() {} });
    assert.match(root.textContent, /1–1 of 1 agents/);
    click(byLabel('Memory for worker-one'));
    assert.equal(memoryReads.length, 0, 'Opening controls is lazy');
    click(byText('Search notes')); await flush();
    assert.deepEqual(memoryReads, ['worker-one']);
    click(byText('New note'));
    const content = byLabel('Note content'); content.value = 'Preserve this unfinished worker note'; content.listeners.get('input')();
    const filter = byLabel('Search team'); filter.value = '';
    lookup(node => node.tagName === 'FORM' && node.children.includes(filter)).listeners.get('submit')({ preventDefault() {} });
    click(byLabel('Memory for child-00'));
    assert.match(root.textContent, /Finish or discard the current note/);
    assert.equal(byLabel('Note content').value, 'Preserve this unfinished worker note');
    assert.deepEqual(memoryReads, ['worker-one']);
    click(byText('Discard edits')); click(byLabel('Memory for child-00'));
    click(byText('Search notes')); await flush();
    assert.deepEqual(memoryReads, ['worker-one', 'child-00']);
    assert.match(root.textContent, /Read access denied for child-00/);
    assert.match(root.textContent, /Research lead Team/);
    mount.suspend(); mount.resume(); await flush();
    assert.match(root.textContent, /Reviewer 0 memory/);
    assert.equal(memoryReads.length, 2, 'Resume must not refetch child memory automatically');
    mount.dispose();
  } finally {
    globalThis.document = previousDocument;
  }
});

test("Direct reports open on active agents and the Show agents choice brings archived ones back", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { activeElement: null, createElement: (tagName) => new FakeNode(tagName) };
  try {
    const root = new FakeNode("main");
    const teamGraph = graph();
    teamGraph.capsules.push(...Array.from({ length: 14 }, (_, index) => capsule(`old-${String(index).padStart(2, '0')}`, {
      capsule_kind: 'reviewer', parent_capsule_id: 'research', name: `Archived ${index}`, status: 'archived'
    })));
    teamGraph.mailboxes = teamGraph.capsules.map(item => mailbox(item.capsule_id));
    const lookup = predicate => {
      const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean);
      return visit(root);
    };
    const byLabel = label => lookup(node => node.attributes.get('aria-label') === label);
    const flush = () => new Promise(resolve => setImmediate(resolve));
    const renderers = createOrchestratorWorkspaceRenderers({
      panel: () => root,
      getSelectedCapsuleId: () => "research",
      applicationClient: { invoke: async () => teamGraph },
      apiClient: { discover: async () => routingCapabilityCatalog([availableRoutingCapability()]) },
      orchestratorClient: {
        listOperations: async () => ({ operations: [], nextCursor: null }),
        resolveCapsule: async () => ({ capsuleId: "research", sessionId: "session-research",
          capsuleKind: "sub_orchestrator", status: "active", revision: 2, name: "Research lead", projectIds: ["project-one"] })
      },
      conversationClient: { open: async () => null, state: () => null, subscribe: () => () => {} },
      canvasClient: { directory: async () => ({ summaries: [], truncated: false }), snapshot: async () => ({}) },
      operationsClient: {
        readOperation: async () => ({}),
        readInbox: async () => ({ schema_version: 1, capsule_id: "research", mailbox_revision: 0, next_sequence: 1,
          page: { before_sequence: null, next_before_sequence: null, has_older: false, requested_limit: 50 }, messages: [] }),
        readLogs: async () => ({ state: "available", records: [] })
      },
      governanceClient: { manageOrchestrator: async () => ({ ok: true }) },
      makeIdentity: (prefix) => `${prefix}-test`,
      artifactClient: { readDetail: async () => ({}) },
      productStateClient: { subscribe(_selector, listener) {
        listener({ state: "idle", label: "idle / unknown", capsule: null, updatedAtMs: null }); return () => true; } }
    });
    const mount = renderers.team();
    await flush();
    const scope = byLabel('Show agents');
    assert.equal(scope.tagName, 'SELECT');
    assert.deepEqual(scope.children.map(option => [option.value, option.textContent]), [['active', 'Active'], ['all', 'All']]);
    assert.equal(scope.value, 'active');
    assert.match(root.textContent, /1–1 of 1 agents/, 'only the active worker is listed by default');
    assert.equal(byLabel('Memory for old-00'), undefined);
    const next = lookup(node => node.tagName === 'BUTTON' && node.textContent === 'Next agents');
    assert.equal(next, undefined, 'one page needs no paging');
    scope.value = 'all';
    scope.listeners.get('change')();
    assert.equal(byLabel('Show agents').value, 'all');
    assert.match(root.textContent, /1–12 of 15 agents/, 'All includes archived agents and starts at the first page');
    assert.ok(byLabel('Memory for old-00'));
    const search = byLabel('Search team'); search.value = 'old-13';
    lookup(node => node.tagName === 'FORM' && node.children.includes(search)).listeners.get('submit')({ preventDefault() {} });
    assert.match(root.textContent, /1–1 of 1 agents/);
    const scopeAgain = byLabel('Show agents'); scopeAgain.value = 'active';
    scopeAgain.listeners.get('change')();
    assert.match(root.textContent, /0 agents/);
    assert.match(root.textContent, /No direct reports match this search\./);
    mount.dispose();
  } finally {
    globalThis.document = previousDocument;
  }
});

test("Process preserves live disclosure changes before queued toggle delivery", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = {
    activeElement: null,
    createElement: (tagName) => new FakeNode(tagName)
  };
  let mount;
  try {
    const root = new FakeNode("main");
    const reports = [];
    const calls = [];
    const tick = () => new Promise((resolve) => setImmediate(resolve));
    const settle = async () => { await tick(); await tick(); };
    const walk = (node) => [node, ...node.children.flatMap(
      (child) => child instanceof FakeNode ? walk(child) : []
    )];
    const find = (predicate) => walk(root).find(predicate);
    const dependencies = {
      panel: () => root,
      getSelectedCapsuleId: () => "research",
      applicationClient: {
        invoke: async (path) => {
          calls.push(["invoke", path]);
          if (path.includes("action=routing")) return { status: "bound", policy_sha256: "e".repeat(64) };
          const snapshot = graph();
          // A selected agent can change between two independent network reads.
          snapshot.capsules.find((capsule) => capsule.capsule_id === "research").revision = 3;
          return snapshot;
        }
      },
      apiClient: {
        discover: async () => {
          calls.push(["discover"]);
          return routingCapabilityCatalog([
            availableRoutingCapability(), availableOrchestratorsReadCapability()
          ]);
        }
      },
      orchestratorClient: {
        resolveCapsule: async () => {
          calls.push(["resolve"]);
          return {
            capsuleId: "research", sessionId: "session-research",
            capsuleKind: "sub_orchestrator", status: "active", revision: 2,
            name: "Research lead", projectIds: ["project-one"]
          };
        },
        listOperations: async () => {
          calls.push(["list"]);
          return {
            operations: ["operation-one", "operation-two"].map((operation_id) => ({
              operation_id, status: "completed", workload_count: 0, created_at_ns: 1
            })),
            nextCursor: null
          };
        }
      },
      conversationClient: {
        open() { assert.fail("unexpected conversationClient.open call"); },
        state() { assert.fail("unexpected conversationClient.state call"); },
        subscribe() { assert.fail("unexpected conversationClient.subscribe call"); }
      },
      artifactClient: {
        readDetail() { assert.fail("unexpected artifactClient.readDetail call"); }
      },
      canvasClient: {
        directory: async () => {
          calls.push(["directory"]);
          return { summaries: [], truncated: false };
        },
        snapshot() { assert.fail("unexpected canvasClient.snapshot call"); }
      },
      operationsClient: {
        readInbox() { assert.fail("unexpected operationsClient.readInbox call"); },
        readLogs() { assert.fail("unexpected operationsClient.readLogs call"); },
        readOperation: async (operationId, options) => {
          calls.push(["read", operationId]);
          assert.ok(Number.isInteger(options.limit) && options.limit > 0);
          assert.ok(options.signal);
          return {
            snapshot: {
              operation_id: operationId, owner_id: "research", state: "completed",
              phase: "complete", mode: "job", source_authority: "durable_operation_graph",
              source_revision: 2, updated_at_ns: 1_700_000_000_100_000_000,
              event_cursor: 0, lifecycle: [], jobs: [], final_receipt: null,
              failure: null, donor_provenance: {}
            },
            event_page: { events: [] }
          };
        }
      },
      governanceClient: {
        manageOrchestrator: async () => { assert.fail("unexpected write"); }
      },
      makeIdentity: (prefix) => `${prefix}-test`,
      productStateClient: {
        subscribe(_selector, listener) {
          listener({ state: "ready", label: "ready / fresh", capsule: null, updatedAtMs: 1 });
          return () => true;
        }
      },
      reportError: (context, error) => reports.push([context, error])
    };
    mount = createOrchestratorWorkspaceRenderers(dependencies).process();
    await settle();
    assert.equal(calls.filter(([kind]) => kind === "resolve").length, 0,
      "one validated graph snapshot supplies the selected agent identity");
    assert.equal(calls.filter(([kind, path]) => kind === "invoke" && path.includes("action=snapshot")).length, 1);

    const inspect = async (operationId) => {
      const select = find((node) => node.dataset.focusKey === "orchestrator.process.run");
      assert.ok(select);
      select.value = operationId;
      const button = find((node) => node.tagName === "BUTTON" && node.textContent === "Inspect run");
      assert.ok(button);
      button.listeners.get("click")();
      await settle();
    };
    const current = () => ["Run details", "Stages"].map((label) => {
      const node = find((candidate) => candidate.tagName === "DETAILS" &&
        candidate.children.some((child) => child.tagName === "SUMMARY" && child.textContent === label));
      assert.ok(node, label);
      return node;
    });
    const assertOpen = (expected) => assert.deepEqual(current().map((node) => node.open), expected);
    const deliverWithoutEffects = async (nodes) => {
      const beforeNodes = walk(root);
      const beforeCalls = calls.slice();
      for (const node of nodes) node.listeners.get("toggle")();
      await settle();
      const afterNodes = walk(root);
      assert.equal(afterNodes.length, beforeNodes.length);
      afterNodes.forEach((node, index) => assert.equal(node, beforeNodes[index]));
      assert.deepEqual(calls, beforeCalls);
    };

    await inspect("operation-one");
    assertOpen([false, false]);
    const first = current();
    // Native open changes synchronously; deliberately withhold queued toggle.
    first.forEach((node) => { node.open = true; });
    await inspect("operation-one");
    assertOpen([true, true]);
    first.forEach((node) => assert.equal(root.contains(node), false));
    first.forEach((node) => { node.open = false; });
    await deliverWithoutEffects(first);
    await inspect("operation-one");
    assertOpen([true, true]);

    // Loading/refresh replacement also captures before removing the live nodes.
    current()[0].open = false;
    mount.load();
    await settle();
    await inspect("operation-one");
    assertOpen([false, true]);

    // Normal delivered close updates local state without fetching or drawing.
    const closing = current();
    closing.forEach((node) => { node.open = false; });
    await deliverWithoutEffects(closing);
    await inspect("operation-one");
    assertOpen([false, false]);

    // A pending open on the old operation must not override the explicit reset.
    const oldOperation = current();
    oldOperation.forEach((node) => { node.open = true; });
    await inspect("operation-two");
    assertOpen([false, false]);
    await deliverWithoutEffects(oldOperation);
    await inspect("operation-two");
    assertOpen([false, false]);

    // Returning to the old identity still must not accept its detached events.
    await inspect("operation-one");
    assertOpen([false, false]);
    await deliverWithoutEffects(oldOperation);
    await inspect("operation-one");
    assertOpen([false, false]);
    assert.deepEqual(reports, []);

    // AR runs use their canonical output/review endpoint. Keep a selected run
    // inspectable when the next directory read no longer contains its page.
    dependencies.orchestratorClient.listOperations = async () => ({ operations: [], nextCursor: null });
    dependencies.orchestratorClient.readExecution = async (owner, operationId, { signal }) => {
      assert.equal(owner, 'research'); assert.ok(signal);
      calls.push(['native-read', operationId]);
      return { operation: { operation_id: operationId, owner_capsule_id: owner, status: 'completed',
        workloads: [{ workload_id: 'review', owner_capsule_id: 'reviewer', state: 'completed', attempt: 1 }] },
      outputs: { review: { role: 'reviewer', review: { verdict: 'approved' }, artifact: { sha256: 'a'.repeat(64) } } },
      output_pages: { review: { offset: 0, complete: true, content: JSON.stringify({ schema_version: 2,
        verdict: 'approved', summary: 'Canonical independent review is visible.', blocking_findings: [], suggested_tasks: [] }) } } };
    };
    const genericReads = calls.filter(([kind]) => kind === 'read').length;
    mount.load(); await settle();
    const retained = find(node => node.dataset.focusKey === 'orchestrator.process.run');
    assert.equal(retained.value, 'operation-one');
    assert.ok(retained.children.some(node => node.value === 'operation-one'));
    await inspect('operation-one');
    assert.match(root.textContent, /Canonical independent review is visible/);
    assert.match(root.textContent, /1 saved outputs/);
    assert.doesNotMatch(root.textContent, /CleanupNot confirmed/);
    assert.equal(calls.filter(([kind]) => kind === 'read').length, genericReads);
    assert.deepEqual(calls.filter(([kind]) => kind === 'native-read'), [['native-read', 'operation-one']]);
    assert.deepEqual(reports, []);

    const savedPanel = find(node => node.className.includes('orchestration-run'));
    assert.ok(savedPanel);
    mount.onProductState({}, {}, { capsuleDirectoryChanged: true });
    await settle();
    assert.equal(find(node => node.className.includes('orchestration-run')), savedPanel,
      'same-owner directory refresh must keep the inspected evidence panel');
    assert.match(root.textContent, /Canonical independent review is visible/);
    dependencies.orchestratorClient.listOperations = async () => { throw new Error('Temporary read timeout'); };
    mount.onProductState({}, {}, { capsuleDirectoryChanged: true });
    await settle();
    assert.match(root.textContent, /Runs unavailable\. Temporary read timeout/);
    assert.match(root.textContent, /Canonical independent review is visible/);
    assert.equal(find(node => node.className.includes('orchestration-run')), savedPanel);
    assert.equal(calls.filter(([kind]) => kind === 'native-read').length, 1,
      'background refresh must not repeat the saved output read');
    dependencies.orchestratorClient.listOperations = async () => ({ operations: [], nextCursor: null });
    find(node => node.tagName === 'BUTTON' && node.textContent === 'Retry runs').listeners.get('click')();
    await settle();
    assert.doesNotMatch(root.textContent, /Runs unavailable/);
    assert.equal(find(node => node.className.includes('orchestration-run')), savedPanel);
  } finally {
    mount?.dispose();
    globalThis.document = previousDocument;
  }
});

test('directory updates refresh only the same Process owner in place', () => {
  const calls = [];
  const uiState = { route: { workspaceId: 'chat', tabId: 'process' }, selectedCapsuleId: 'research', productState: {} };
  const refresh = vm.runInNewContext(`${shellDeclaration('refreshCapsuleDirectoryWorkspace')}\nrefreshCapsuleDirectoryWorkspace`, {
    uiState,
    elements: { workspacePanel: { querySelector: () => ({ replaceWith: value => calls.push(['selector', value]) }) } },
    currentWorkspaceFocusKey: () => 'orchestrator.selector',
    invokeActiveMountHook: (...args) => { calls.push(['hook', ...args]); return true; },
    orchestratorSelector: () => 'updated-selector',
    restoreWorkspaceFocus: key => calls.push(['focus', key]),
    rerenderCurrentWorkspace: () => calls.push(['remount'])
  });
  refresh('research');
  assert.deepEqual(calls.map(row => row[0]), ['hook', 'selector', 'focus']);
  assert.equal(calls[0][1], 'onProductState');
  assert.equal(calls[0][4].capsuleDirectoryChanged, true);
  calls.length = 0;
  uiState.selectedCapsuleId = 'different-owner';
  refresh('research');
  assert.deepEqual(calls, [['remount']], 'changing owners must discard the old view and its requests');
  calls.length = 0;
  uiState.route.tabId = 'team';
  refresh('different-owner');
  assert.deepEqual(calls, [['remount']], 'other workspaces retain their existing refresh semantics');
});

test("all six renderers complete one finite mounted read without timers or invented writes", async () => {
  const previousDocument = globalThis.document;
  const modelReads = [];
  globalThis.document = {
    body: new FakeNode("body"),
    activeElement: null,
    createElement: (tagName) => new FakeNode(tagName)
  };
  try {
    const native = `sha256:${"c".repeat(64)}`;
    const directory = {
      summaries: [{
        canvas_id: "canvas-one",
        owner_capsule_id: "research",
        session_id: "session-research",
        operation_id: "operation-one",
        project_id: "project-one",
        name: "Primary Canvas",
        lifecycle: "active",
        revision: 2,
        change_token: "x".repeat(43),
        updated_at_ns: 1_700_000_000_100_000_000
      }],
      truncated: false
    };
    const canvas = {
      canvas_id: "canvas-one",
      owner_capsule_id: "research",
      session_id: "session-research",
      nodes: [{
        node_kind: "artifact",
        reference_id: native,
        node_id: "artifact-node",
        label: "Checked result"
      }]
    };
    const inbox = {
      schema_version: 1,
      capsule_id: "research",
      mailbox_revision: 4,
      next_sequence: 2,
      page: { before_sequence: null, next_before_sequence: null, has_older: false, requested_limit: 50 },
      messages: [{
        schema_version: 1,
        message_id: "message-one",
        sender_agent_id: "rocko",
        recipient_agent_id: "research",
        message_type: "evidence",
        visibility: "read",
        state: "delivered",
        sequence: 1,
        created_at_ms: 1_700_000_000_000,
        deadline_at_ms: null,
        payload: { check: "passed" },
        artifact_refs: [{ artifact_id: native }]
      }]
    };
    const operation = {
      snapshot: {
        operation_id: "operation-one",
        owner_id: "research",
        state: "active",
        phase: "progress",
        mode: "job",
        source_authority: "orchestrator",
        source_revision: 2,
        updated_at_ns: 1_700_000_000_100_000_000,
        event_cursor: 0,
        lifecycle: [],
        jobs: [],
        final_receipt: null,
        failure: null,
        donor_provenance: {}
      },
      event_page: { events: [] }
    };
    const conversationState = {
      phase: "ready",
      messageCount: 2,
      hasOlder: false,
      streamSequence: 2,
      streamHeadSha256: "d".repeat(64),
      activeTurn: null
    };
    const roots = new Map();
    const reports = [];
    let activeRoot = null;
    let productListener = null;
    const dependencies = {
      panel: () => activeRoot,
      getSelectedCapsuleId: () => "research",
      applicationClient: {
        invoke: async (path, options) => {
          if (path.includes("action=model_selection")) {
            modelReads.push({ path, options });
            return { capsule_id: "research", graph_revision: 4, capsule_revision: 2,
              selected_route_ref: "worker", observed_at_ns: "1792522247397811100",
              default_available: true, default_model: "default", existing_requests: [],
              routes: [{ route_ref: "worker", model: "current" }] };
          }
          return path.includes("action=routing")
            ? { status: "bound", policy_sha256: "e".repeat(64) } : graph();
        }
      },
      apiClient: {
        discover: async () => routingCapabilityCatalog([
          availableRoutingCapability(),
          availableOrchestratorsReadCapability()
        ])
      },
      orchestratorClient: {
        listOperations: async () => ({ operations: [
          { operation_id: "delegated-without-canvas", status: "completed", workload_count: 2, created_at_ns: 1 }
        ], nextCursor: null }),
        resolveCapsule: async () => ({
          capsuleId: "research",
          sessionId: "session-research",
          capsuleKind: "sub_orchestrator",
          status: "active",
          revision: 2,
          name: "Research lead",
          projectIds: ["project-one"]
        })
      },
      conversationClient: {
        open: async () => ({ id: "conversation" }),
        state: () => conversationState,
        subscribe(_handle, listener) {
          listener(conversationState);
          return () => true;
        }
      },
      canvasClient: { directory: async () => directory, snapshot: async () => canvas },
      operationsClient: {
        readOperation: async () => operation,
        readInbox: async () => inbox,
        readLogs: async () => ({
          state: "available",
          records: [{
            event_id: "log-" + "f".repeat(32),
            event_type: "orchestrator.checked",
            component: "orchestrator",
            level: "INFO",
            outcome: "completed",
            occurred_at: "2026-09-01T00:00:00Z",
            correlation: { capsule_id: "research", operation_id: "operation-one" },
            redactions: [],
            content_included: false
          }]
        })
      },
      governanceClient: { manageOrchestrator: async () => ({ ok: true }) },
      makeIdentity: (prefix) => `${prefix}-test`,
      artifactClient: { readDetail: async () => ({}) },
      productStateClient: {
        subscribe(_selector, listener) {
          productListener = listener;
          listener({ state: "ready", label: "ready / fresh", capsule: null, updatedAtMs: 1 });
          return () => true;
        }
      },
      reportError: (context, error) => reports.push([context, error])
    };
    const renderers = createOrchestratorWorkspaceRenderers(dependencies);
    let shellRemounts = 0;
    const lazyFactory = vm.runInNewContext(
      `${shellDeclaration("workspaceMount")}\n${shellDeclaration("lazyWorkspaceFactory")}\nlazyWorkspaceFactory`,
      {
        runtime: { disposed: false }, document: globalThis.document,
        element(tag, className, text = "") {
          const node = new FakeNode(tag);
          node.className = className;
          node.textContent = text;
          return node;
        },
        reportBrowserError: (context, error) => reports.push([context, error]),
        rerenderCurrentWorkspace: () => { shellRemounts++; }
      }
    );
    const lazyRenderers = lazyFactory(
      async () => ({ createRenderers: () => renderers }),
      "createRenderers", { panel: () => activeRoot }, Object.keys(renderers)
    );
    for (const [name, renderer] of Object.entries(lazyRenderers)) {
      activeRoot = new FakeNode("main");
      roots.set(name, activeRoot);
      const mount = renderer();
      await new Promise((resolve) => setImmediate(resolve));
      await new Promise((resolve) => setImmediate(resolve));
      assert.doesNotMatch(activeRoot.textContent, /READ FAILED/);
      assert.match(activeRoot.textContent, name === "artifacts" ? /Files used by Research lead/ : name === "manage" ? /Research lead settings/ : name === "evidence" ? /Research lead checks/ : new RegExp(`Research lead ${name[0].toUpperCase()}${name.slice(1)}`));
      const walk = (root) => [root, ...root.children.flatMap((child) => child instanceof FakeNode ? walk(child) : [])];
      const beforeUpdate = walk(activeRoot);
      const draft = beforeUpdate.find((node) => node.tagName === "TEXTAREA");
      const expanded = beforeUpdate.find((node) => node.tagName === "DETAILS");
      if (draft) draft.value = "Unsent task draft";
      if (expanded) expanded.open = true;
      productListener({ state: "stale", label: "ready / stale", capsule: null, updatedAtMs: 2 });
      mount.onProductState?.({ status: "refreshing", updatedAtMs: 2 });
      assert.equal(shellRemounts, 0, "the shell must not remount a workspace that owns its product subscription");
      assert.deepEqual(walk(activeRoot), beforeUpdate, "status refresh must preserve the mounted controls");
      if (draft) assert.equal(draft.value, "Unsent task draft");
      if (expanded) assert.equal(expanded.open, true);
      assert.match(activeRoot.textContent, /ready \/ stale/);
      if (name === "context") {
        const nodes = (root) => [root, ...root.children.flatMap((child) => child instanceof FakeNode ? nodes(child) : [])];
        const find = (predicate) => nodes(activeRoot).find(predicate);
        const tick = () => new Promise((resolve) => setImmediate(resolve));
        const hit = { capsule_id: "research", stream_id: "session/research", sequence: 1,
          excerpt: "Archived decision", event_type: "chat.user.message", occurred_at_ns: 1_700_000_000_000_000_000,
          receipt_sha256: "a".repeat(64) };
        const calls = [];
        const originalInvoke = dependencies.applicationClient.invoke;
        dependencies.applicationClient.invoke = async (path) => {
          calls.push(path);
          if (path.includes("action=refresh")) return { verification: { ok: true } };
          if (path.includes("action=recall")) return { ...hit, content: "Archived decision <script> is plain text" };
          if (path.includes("action=search")) return { hits: [hit], next_cursor: null };
          return originalInvoke(path);
        };
        const query = find((node) => node.dataset.focusKey === "history.query");
        query.value = "decision";
        query.listeners.get("input")();
        find((node) => node.tagName === "FORM" && nodes(node).includes(query)).listeners.get("submit")({ preventDefault() {} });
        await tick(); await tick();
        assert.match(calls[0], /action=search.*capsule_id=research/);
        assert.match(activeRoot.textContent, /Archived decision/);
        find((node) => node.textContent === "Open message").listeners.get("click")();
        await tick(); await tick();
        assert.match(activeRoot.textContent, /Archived decision <script> is plain text/);
        assert.match(calls.at(-1), /action=recall/);
        dependencies.applicationClient.invoke = async () => ({ hits: [], next_cursor: null, index_behind: true });
        const nextQuery = find((node) => node.dataset.focusKey === "history.query");
        find((node) => node.tagName === "FORM" && nodes(node).includes(nextQuery)).listeners.get("submit")({ preventDefault() {} });
        await tick(); await tick();
        assert.match(activeRoot.textContent, /index is still catching up/);
        assert.doesNotMatch(activeRoot.textContent, /No matching messages/);
        dependencies.applicationClient.invoke = originalInvoke;
      }
      if (name === "manage") {
        const change = walk(activeRoot).find(node => node.dataset.focusKey === "orchestrator.manage.change-model");
        assert.ok(change, "Manage offers future-model selection without a conversation");
        change.listeners.get("click")();
        await new Promise(resolve => setImmediate(resolve));
        await new Promise(resolve => setImmediate(resolve));
        const dialog = globalThis.document.body.children.at(-1);
        assert.equal(dialog.isConnected, true);
        assert.match(dialog.textContent, /Change Research lead/);
        assert.equal(modelReads.length, 1);
        assert.match(modelReads[0].path, /capsule_id=research/);
        assert.equal(modelReads[0].options.method, "GET", "opening never switches or loads");
        mount.suspend();
        assert.equal(dialog.isConnected, false, "leaving Manage closes and aborts its picker");
      }
      mount.dispose();
    }
    assert.deepEqual(reports, []);
    assert.match(roots.get("process").textContent, /operation-one/);
    assert.match(roots.get("process").textContent, /delegated-without-canvas/);
    assert.match(roots.get("process").textContent, /Inspect run/);
    assert.match(roots.get("artifacts").textContent, new RegExp(native));
    assert.match(roots.get("evidence").textContent, /orchestrator\.checked/);
    assert.match(roots.get("manage").textContent, /Change this agent’s status or permissions/);
  } finally {
    globalThis.document = previousDocument;
  }
});


test("editable graph timestamps reject already-rounded browser numbers", () => {
  const value = graph();
  value.schedules[0].next_due_at_ns = 1800000000000000000;
  assert.throws(() => validateOrchestratorGraphSnapshot(value), /exact positive nanosecond/);
  value.schedules[0].next_due_at_ns = "1800000000000000001";
  value.goals[0].deadline_at_ns = "1800000000000000002";
  assert.equal(validateOrchestratorGraphSnapshot(value), value);
});


test('Process navigation retains owner drafts and reviewed inputs while slow secondary reads stay isolated', async () => {
  const oldDocument = globalThis.document;
  class ProcessNode extends FakeNode {
    constructor(tag) { super(tag); this.style = {}; this.parentNode = null; this.open = false; this._value = undefined; }
    get options() { return this.children.filter(child => child.tagName === 'OPTION'); }
    get value() { return this.tagName === 'SELECT' ? this._value ?? this.options.find(o => o.selected)?.value ?? this.options[0]?.value ?? '' : this._value ?? ''; }
    set value(value) { this._value = String(value); }
    get parentElement() { return this.parentNode; }
    focus() { document.activeElement = this; }
    setSelectionRange(start, end, direction) { this.selectionStart = start; this.selectionEnd = end; this.selectionDirection = direction; }
    remove() { if (this.contains(document.activeElement)) document.activeElement = null; if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; }
    append(...items) { for (const item of items) { item.remove?.(); item.parentNode = this; this.children.push(item); } }
    replaceChildren(...items) { for (const child of [...this.children]) child.remove?.(); this.children = []; this._text = ''; this.append(...items); }
    removeAttribute(name) { this.attributes.delete(name); }
    dispatchEvent(event) { this.listeners.get(event.type)?.(event); if (event.bubbles) this.parentNode?.dispatchEvent(event); return true; }
  }
  const docEvents = new EventTarget();
  globalThis.document = { createElement: tag => new ProcessNode(tag), activeElement: null, visibilityState: 'visible',
    addEventListener: (...args) => docEvents.addEventListener(...args), removeEventListener: (...args) => docEvents.removeEventListener(...args) };
  let mount;
  try {
    const root = new ProcessNode('main'), reports = [], notices = [], events = [];
    const flatten = node => [node, ...node.children.flatMap(flatten)];
    const lookup = predicate => flatten(root).find(predicate);
    const field = title => lookup(node => node.attributes.get('aria-label') === title);
    const click = title => lookup(node => node.tagName === 'BUTTON' && node.textContent === title).listeners.get('click')();
    const tick = async () => { for (let i = 0; i < 80; i++) await Promise.resolve(); };
    let owner = 'research', scroll = 0, subscribers = 0, identity = 0, runsRead = 0, canvasRead = 0;
    let releaseRuns, failCanvas;
    const runsGate = new Promise(resolve => { releaseRuns = resolve; });
    const canvasGate = new Promise((_resolve, reject) => { failCanvas = reject; });
    const noop = async () => null;
    const snapshot = graph();
    for (let i = 0; i < 8; i++) { snapshot.capsules.push(capsule(`extra-${i}`)); snapshot.mailboxes.push(mailbox(`extra-${i}`)); }
    const deps = {
      panel: () => root, getSelectedCapsuleId: () => owner,
      applicationClient: { invoke: async () => snapshot }, apiClient: { discover: noop },
      orchestratorClient: { resolveCapsule: noop,
        listOperations: async (_owner, { signal }) => { runsRead++; events.push(signal); return runsRead === 1 ? runsGate : { operations: [], nextCursor: null }; },
        listWorkflows: async () => ({ workflows: [], hasMore: false, nextCursor: null }),
        readWorkflow: async () => { throw new Error('No workflow selected'); } },
      canvasClient: { snapshot: noop, directory: async () => { canvasRead++; return canvasRead === 1 ? canvasGate : { summaries: [], truncated: false }; } },
      conversationClient: { open: noop, state: noop, subscribe: noop },
      operationsClient: { readOperation: noop, readInbox: noop, readLogs: noop }, artifactClient: { readDetail: noop },
      governanceClient: { manageOrchestrator: () => assert.fail('Draft navigation must never write') },
      makeIdentity: prefix => `${prefix}:${++identity}`,
      productStateClient: { subscribe: () => { subscribers++; return () => { subscribers--; }; } },
      reportError: (context, error) => reports.push([context, error]), notify: value => notices.push(value),
      getProcessScroll: () => scroll, setProcessScroll: value => { scroll = value; }
    };
    const renderers = createOrchestratorWorkspaceRenderers(deps);
    mount = renderers.process(); await tick();
    assert.match(root.textContent, /Research lead Process/);
    assert.ok(field('Parallel workers'), 'primary workflow mounts while both secondary requests remain pending');
    assert.match(root.textContent, /Reading runs/);
    assert.doesNotMatch(root.textContent, /No runs for this agent/);
    assert.equal(runsRead, 1); assert.equal(canvasRead, 1);
    field('Parallel workers').value = '7';
    field('Goal ID').value = 'goal:draft'; field('Objective').value = 'Keep this objective';
    const goalSection = lookup(node => node.tagName === 'DETAILS' && node.children[0]?.textContent === 'New goal');
    goalSection.open = true;
    const review = flatten(goalSection).find(node => node.tagName === 'BUTTON' && node.textContent === 'Review request');
    const execute = flatten(goalSection).find(node => node.tagName === 'BUTTON' && node.textContent === 'Run reviewed request');
    review.listeners.get('click')(); assert.equal(execute.disabled, false);
    const focused = field('Objective'); focused.focus(); focused.setSelectionRange(5, 9, 'forward');
    failCanvas(new Error('Canvas timeout')); await tick();
    assert.match(root.textContent, /Canvas links unavailable/);
    assert.equal(document.activeElement, focused, 'secondary redraw retains the live field and focus');
    assert.deepEqual([focused.selectionStart, focused.selectionEnd], [5, 9]);
    assert.equal(field('Parallel workers').value, '7');
    assert.equal(field('Goal ID').value, 'goal:draft');
    click('Retry canvas links'); await tick();
    assert.equal(canvasRead, 2); assert.equal(runsRead, 1, 'retry only the failed secondary lane');
    scroll = 321;
    mount.dispose(); assert.equal(events[0].aborted, true); assert.equal(subscribers, 0);
    owner = 'rocko'; mount = renderers.process(); await tick();
    assert.equal(field('Parallel workers').value, '4', 'another owner starts with independent draft');
    field('Parallel workers').value = '3';
    mount.dispose(); owner = 'research'; scroll = 0;
    mount = renderers.process(); await tick();
    assert.equal(field('Parallel workers').value, '7');
    assert.equal(field('Goal ID').value, 'goal:draft');
    assert.equal(field('Objective').value, 'Keep this objective');
    assert.equal(scroll, 321);
    const restoredGoal = lookup(node => node.tagName === 'DETAILS' && node.children[0]?.textContent === 'New goal');
    assert.equal(restoredGoal.open, true);
    assert.equal(flatten(restoredGoal).find(node => node.textContent === 'Run reviewed request').disabled, true,
      'a locally reviewed command must be reviewed again after remount');
    releaseRuns({ operations: [{ operation_id: 'stale-run', status: 'completed' }], nextCursor: null }); await tick();
    assert.doesNotMatch(root.textContent, /stale-run/);
    assert.equal(reports.length, 1); assert.match(reports[0][1].message, /Canvas timeout/);
    assert.equal(subscribers, 1); assert.deepEqual(notices, []);
    mount.dispose(); owner = 'rocko'; mount = renderers.process(); await tick();
    assert.equal(field('Parallel workers').value, '3');
    for (let i = 0; i < 8; i++) {
      mount.dispose(); owner = `extra-${i}`; mount = renderers.process(); await tick();
      field('Parallel workers').value = '2';
      assert.equal(subscribers, 1, 'only the current owner keeps a live subscription');
    }
    mount.dispose(); owner = 'research'; mount = renderers.process(); await tick();
    assert.equal(field('Parallel workers').value, '4', 'old owner draft is evicted at the explicit eight-owner bound');
    assert.ok(notices.some(message => message.includes('Old Process draft for research')));
  } finally { mount?.dispose(); globalThis.document = oldDocument; }
});
