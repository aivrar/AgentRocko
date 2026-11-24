import assert from "node:assert/strict";
import test from "node:test";
import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";
import { buildTeamGovernanceControls } from "../../src/agent_rocko/ui/governance-workspaces.js";

function request() {
  return {
    action: "create", capsule_id: "child", parent_capsule_id: "research",
    capsule_kind: "sub_orchestrator", origin: "delegated", name: "Child",
    objective: "Return a bounded answer", isolation_level: "logical",
    project_ids: ["project-one"], capability_ids: ["artifacts.read"],
    can_create_children: false, max_descendant_depth: 0, command_id: "capsule-create-command",
    share_with_creator: true
  };
}

function clientFixture() {
  const calls = [];
  const client = new GovernanceClient({
    invoke: async (path, options) => {
      calls.push({ path, body: { ...options.body }, method: options.method });
      return {};
    }
  });
  return { client, calls };
}

test('conversation options retain exact bounded source identity and reject invalid combinations', async () => {
  const { client, calls } = clientFixture();
  for (const mode of ['fresh', 'sterile', 'fork_conversation', 'resume_summary']) {
    const conversation = { mode, ...(['fresh','sterile'].includes(mode) ? {} : {
      source_capsule_id: 'research', through_sequence: 12, max_context_bytes: 2048,
      ...(mode === 'resume_summary' ? { checkpoint_id: 'summary-1' } : {})
    }) };
    await client.manageOrchestrator({ ...request(), conversation });
    assert.deepEqual(calls.at(-1).body.conversation, conversation);
  }
  for (const conversation of [{ mode: 'sterile', source_capsule_id: 'research' }, { mode: 'fork_conversation' },
    { mode: 'fork_conversation', source_capsule_id: 'child' }, { mode: 'fork_conversation', source_capsule_id: 'research', through_sequence: 1.2 },
    { mode: 'resume_summary', source_capsule_id: 'research', max_context_bytes: 17000 }]) {
    await assert.rejects(client.manageOrchestrator({ ...request(), conversation }), TypeError);
  }
  await assert.rejects(client.manageOrchestrator({ ...request(), capsule_kind: 'worker', conversation: { mode: 'fresh' } }), TypeError);
  assert.equal(calls.length, 4);
});

test("create preserves omitted, null, and both configured routes on the wire", async () => {
  const { client, calls } = clientFixture();
  const payloads = [request(), ...[null, "model-route:worker", "model-route:reviewer", "endpoint:small", "model-route:lmstudio/ar-lms-one"].map(
    (model_route_ref) => ({ ...request(), model_route_ref })
  )];
  for (const payload of payloads) await client.manageOrchestrator(payload);
  assert.deepEqual(calls, payloads.map((body) => ({ path: "/orchestrators/actions", method: "POST", body })));
  assert.equal(Object.hasOwn(calls[0].body, "model_route_ref"), false);
});

test("invalid routes and inexact action fields reject before backend invocation", async () => {
  const { client, calls } = clientFixture();
  for (const model_route_ref of [undefined, "", " model-route:worker", "model-route:reviewer ", "x".repeat(257), false, 0, [], {}]) {
    await assert.rejects(client.manageOrchestrator({ ...request(), model_route_ref }), TypeError);
  }
  const missing = request();
  delete missing.objective;
  await assert.rejects(client.manageOrchestrator(missing), TypeError);
  await assert.rejects(client.manageOrchestrator({ ...request(), endpoint: "https://example.test" }), TypeError);
  const transition = {
    action: "transition", capsule_id: "research", status: "paused",
    checkpoint_id: null, command_id: "transition-command"
  };
  for (const model_route_ref of [null, "model-route:worker", "model-route:reviewer"]) {
    await assert.rejects(client.manageOrchestrator({ ...transition, model_route_ref }), TypeError);
  }
  await assert.rejects(client.manageOrchestrator({ ...transition, extra: true }), TypeError);
  assert.deepEqual(calls, []);
  await client.manageOrchestrator(transition);
  assert.deepEqual(calls, [{ path: "/orchestrators/actions", method: "POST", body: transition }]);
});

class FakeNode {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase(); this.className = ""; this.children = [];
    this.listeners = new Map(); this.attributes = new Map(); this._text = "";
    this.value = ""; this.checked = false; this.disabled = false; this.dataset = {};
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((item) => item?.textContent ?? "").join(""); }
  append(...items) { this.children.push(...items); }
  insertBefore(item, before) { const index = this.children.indexOf(before); if (index < 0) this.children.push(item); else this.children.splice(index, 0, item); }
  replaceChildren(...items) { this._text = ""; this.children = [...items]; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(name, listener) { this.listeners.set(name, listener); }
  dispatchEvent(event) { this.listeners.get(event.type)?.(event); return true; }
}

function nodes(root, predicate) {
  return [ ...(predicate(root) ? [root] : []), ...root.children.flatMap((child) => child instanceof FakeNode ? nodes(child, predicate) : []) ];
}

function control(panel, label) {
  const shell = nodes(panel, (node) => node.tagName === "LABEL" && node.children.some(
    (child) => child.tagName === "SPAN" && child.textContent === label
  ));
  assert.equal(shell.length, 1);
  return shell[0].children.find((node) => ["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName));
}

const projection = {
  capsule: {
    capsule_id: "research", name: "Research", status: "active", capsule_kind: "sub_orchestrator",
    project_ids: ["project-one"], capability_ids: ["artifacts.read"],
    can_create_children: true, max_descendant_depth: 3
  },
  parent: { capsule_id: "rocko", name: "Rocko" }, children: [], goals: [], teams: [], grants: []
};

test('conversation controls scope the reviewed request and omit disabled history inputs', async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const { client, calls } = clientFixture();
    const root = buildTeamGovernanceControls({ governanceClient: client, projection, graph: { capsules: [] },
      makeIdentity: (prefix) => prefix + '-command', onCommitted: () => {}, reportError: () => {} });
    for (const selection of nodes(root, (node) => node.tagName === 'SELECT')) selection.value = (selection.children.find((o) => o.selected) || selection.children[0])?.value ?? '';
    const panel = nodes(root, (node) => node.children.some((c) => c.tagName === 'H3' && c.textContent === 'Create a child capsule'))[0];
    control(panel, 'Capsule ID').value = 'child'; control(panel, 'Display name').value = 'Child'; control(panel, 'Objective').value = 'Continue';
    const mode = control(panel, 'Starting context'); const source = control(panel, 'Source agent');
    const point = control(panel, 'History point'); const checkpoint = control(panel, 'Summary checkpoint');
    const review = nodes(panel, n => n.tagName === 'BUTTON' && n.textContent === 'Review request')[0];
    const run = nodes(panel, n => n.tagName === 'BUTTON' && n.textContent === 'Run reviewed request')[0];
    const preview = nodes(panel, n => n.tagName === 'PRE')[0];
    mode.value = 'resume_summary'; mode.dispatchEvent({ type: 'change' });
    assert.equal(source.disabled, false); assert.equal(checkpoint.disabled, false);
    source.value = 'research'; point.value = '42'; checkpoint.value = 'summary-1';
    await review.listeners.get('click')();
    assert.deepEqual(JSON.parse(preview.textContent).conversation, { mode: 'resume_summary', source_capsule_id: 'research', through_sequence: 42, checkpoint_id: 'summary-1', max_context_bytes: 8192 });
    mode.value = 'sterile'; mode.dispatchEvent({ type: 'change' }); panel.dispatchEvent({ type: 'change' });
    assert.equal(source.disabled, true); assert.equal(checkpoint.disabled, true); assert.equal(run.disabled, true);
    await review.listeners.get('click')(); await run.listeners.get('click')();
    assert.deepEqual(calls[0].body.conversation, { mode: 'sterile' });
  } finally { globalThis.document = previousDocument; }
});

for (const selectedRoute of ["", "model-route:worker", "model-route:reviewer"]) {
  test(`rendered model route requires a fresh exact review: ${selectedRoute || "Configured default"}`, async () => {
    const previousDocument = globalThis.document;
    globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
    try {
      const { client, calls } = clientFixture();
      const errors = [];
      const root = buildTeamGovernanceControls({
        governanceClient: client, projection, graph: { capsules: [] },
        makeIdentity: (prefix) => `${prefix}-command`, onCommitted: () => {},
        reportError: (...args) => errors.push(args)
      });
      // This fake DOM does not implement SELECT defaults or event bubbling.
      for (const selection of nodes(root, (node) => node.tagName === "SELECT")) {
        selection.value = (selection.children.find((option) => option.selected) || selection.children[0])?.value ?? "";
      }
      const panels = nodes(root, (node) => node.children.some(
        (child) => child.tagName === "H3" && child.textContent === "Create a child capsule"
      ));
      assert.equal(panels.length, 1);
      const panel = panels[0];
      control(panel, "Capsule ID").value = "child";
      control(panel, "Display name").value = "Child";
      control(panel, "Objective").value = "Return a bounded answer";
      control(panel, "Role kind").value = "sub_orchestrator";
      const route = control(panel, "Model route");
      assert.equal(route.tagName, "SELECT");
      assert.deepEqual(route.children.map((option) => [option.value, option.textContent]), [
        ["", "Configured default"], ["model-route:worker", "Configured worker"], ["model-route:reviewer", "Configured reviewer"]
      ]);
      assert.equal(route.value, "");
      assert.match(panel.textContent, /follow the configured models and don't change the main chat/);
      const buttons = nodes(panel, (node) => node.tagName === "BUTTON");
      const review = buttons.find((node) => node.textContent === "Review request");
      const run = buttons.find((node) => node.textContent === "Run reviewed request");
      const preview = nodes(panel, (node) => node.tagName === "PRE")[0];
      assert.equal(run.disabled, true);
      await review.listeners.get("click")();
      assert.equal(run.disabled, false);
      assert.deepEqual(JSON.parse(preview.textContent), request());
      assert.deepEqual(calls, []);

      route.value = "model-route:worker";
      panel.dispatchEvent({ type: "change" });
      assert.equal(run.disabled, true);
      // Invoke the handler even though disabled to exercise the stale guard.
      await run.listeners.get("click")();
      assert.match(panel.textContent, /reviewed request is stale/i);
      assert.deepEqual(calls, []);
      await review.listeners.get("click")();
      assert.equal(run.disabled, false);
      assert.equal(JSON.parse(preview.textContent).model_route_ref, "model-route:worker");

      // Signature comparison also protects changes without a bubbled DOM event.
      route.value = "model-route:reviewer";
      await run.listeners.get("click")();
      assert.equal(run.disabled, true);
      assert.deepEqual(calls, []);

      route.value = selectedRoute;
      panel.dispatchEvent({ type: "change" });
      await review.listeners.get("click")();
      const expected = { ...request(), ...(selectedRoute === "" ? {} : { model_route_ref: selectedRoute }) };
      assert.deepEqual(JSON.parse(preview.textContent), expected);
      assert.equal(run.disabled, false);
      assert.deepEqual(calls, []);
      await run.listeners.get("click")();
      assert.deepEqual(calls, [{ path: "/orchestrators/actions", method: "POST", body: expected }]);
      assert.deepEqual(errors, []);
    } finally {
      globalThis.document = previousDocument;
    }
  });
}
