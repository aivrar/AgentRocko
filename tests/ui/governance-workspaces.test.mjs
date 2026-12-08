import assert from "node:assert/strict";
import test from "node:test";
import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";

import {
  buildManageGovernanceControls,
  buildProcessGovernanceControls,
  buildSelfAwarenessWorkbench,
  buildImplementationBrowser,
  workloadEditor,
  normalizeOperationWorkloads
} from "../../src/agent_rocko/ui/governance-workspaces.js";

class FakeNode {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase(); this.className = ""; this.children = [];
    this.listeners = new Map(); this.attributes = new Map(); this._text = "";
    this._value = undefined; this.checked = false; this.disabled = false; this.dataset = {};
    const classes = new Set();
    this.classList = { add: (...names) => names.forEach((name) => classes.add(name)), remove: (...names) => names.forEach((name) => classes.delete(name)),
      contains: (name) => classes.has(name), toggle: (name, force = !classes.has(name)) => (force ? classes.add(name) : classes.delete(name), force) };
  }
  get value() {
    if (this.tagName === "SELECT") return this._value ?? this.children.find(c => c.selected)?.value ?? this.children[0]?.value ?? "";
    return this._value ?? "";
  }
  set value(value) { this._value = String(value); }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((item) => item?.textContent ?? "").join(""); }
  append(...items) { items.forEach((item) => { this.children.push(item); }); }
  insertBefore(item, before) { const index = this.children.indexOf(before); if (index < 0) this.children.push(item); else this.children.splice(index, 0, item); }
  replaceChildren(...items) { this._text = ""; this.children = [...items]; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(name, listener) { this.listeners.set(name, listener); }
  dispatchEvent(event) { this.listeners.get(event.type)?.(event); return true; }
}

function nodes(root, predicate, result = []) {
  if (predicate(root)) result.push(root);
  root.children.forEach((child) => { if (child instanceof FakeNode) nodes(child, predicate, result); });
  return result;
}

const projection = {
  capsule: {
    capsule_id: "research", name: "Research", status: "active", capsule_kind: "sub_orchestrator",
    project_ids: ["project-one"], capability_ids: ["artifacts.read"], can_create_children: true,
  max_descendant_depth: 3
  },
  parent: { capsule_id: "rocko", name: "Rocko" }, children: [], goals: [], teams: [], grants: []
};

test("review specialties use readable labels and preserve exact assignment phases", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const editor = workloadEditor(projection, { capsules: [projection.capsule] }, { compact: true });
    const selects = nodes(editor.root, (node) => node.tagName === "SELECT");
    const choice = selects.find((node) => node.children.some((option) => option.value === "operation.api-contract.reviewer"));
    assert.ok(choice);
    const labels = new Map(choice.children.map((option) => [option.value, option.textContent]));
    assert.equal(labels.get("operation.api-contract.reviewer"), "API contracts");
    assert.equal(labels.get("operation.completion.reviewer"), "Completion and integration");
    assert.equal(labels.get("operation.specialist-review.reviewer"), "Safety and permissions");
    assert.ok([...labels.values()].every((label) => !label.startsWith("operation.")));
    for (const select of selects) for (const option of select.children) {
      if (option.value?.startsWith("operation.")) assert.ok(!option.textContent.startsWith("operation."), option.value);
    }
    assert.equal(nodes(editor.root, (node) => node.tagName === "DETAILS").every((node) => node.open === false), true);
  } finally { globalThis.document = previousDocument; }
});

test("focused worker procedures survive editing, saving and restoring the assignment", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const graph = { capsules: [projection.capsule,
      { capsule_id: "worker", parent_capsule_id: "research", capsule_kind: "worker", status: "active" },
      { capsule_id: "reviewer", parent_capsule_id: "research", capsule_kind: "reviewer", status: "active" }
    ] };
    const editor = workloadEditor(projection, graph);
    const phase = nodes(editor.root, n => n.tagName === "SELECT")
      .find(n => n.children.some(o => o.value === "operation.ui-author.worker"));
    const prompts = nodes(editor.root, n => n.tagName === "TEXTAREA");
    prompts[0].value = "Implement the assigned screen.";
    prompts[1].value = "Review its behavior independently.";
    for (const value of ["ui-author", "test-author", "docs-drift", "pre-mortem", "debate", "synthesis"]) {
      phase.value = `operation.${value}.worker`;
      const request = editor.value();
      assert.equal(request[0].routing_phase, phase.value);
      const restored = workloadEditor(projection, graph, { initialDraft: editor.exportDraft() });
      assert.deepEqual(restored.value(), request);
    }
  } finally { globalThis.document = previousDocument; }
});

test('explicit local thinking survives workflow draft export and restore', () => {
  const previousDocument = globalThis.document;
  globalThis.document = {createElement: tag => new FakeNode(tag)};
  try {
    const graph = {capsules:[projection.capsule,
      {capsule_id:'worker',parent_capsule_id:'research',capsule_kind:'worker',status:'active'},
      {capsule_id:'reviewer',parent_capsule_id:'research',capsule_kind:'reviewer',status:'active'}]};
    const editor = workloadEditor(projection, graph);
    const prompts = nodes(editor.root, n => n.tagName === 'TEXTAREA');
    prompts[0].value='Write the isolated project.'; prompts[1].value='Review it independently.';
    const controls = nodes(editor.root,n => n.tagName==='SELECT' && n.children.some(o => o.textContent==='Engine default'));
    controls[0].value='none';
    const value=editor.value();
    assert.equal(value[0].reasoning_effort,'none');
    assert.equal(Object.hasOwn(value[1],'reasoning_effort'),false);
    const restored=workloadEditor(projection,graph,{initialDraft:editor.exportDraft()});
    assert.deepEqual(restored.value(),value);
  } finally {globalThis.document=previousDocument;}
});

test("code browser rejects late descriptions after folder changes and continues exact pages", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const calls = []; let describe;
    const root = buildImplementationBrowser({
      implementationInventory: async request => {
        calls.push(request);
        return { generation: 2, files: [{ path: "src/service.py" }], next_cursor: request.cursor ? null : "page-2" };
      },
      describeImplementation: () => new Promise(resolve => { describe = resolve; })
    });
    const findButton = label => nodes(root, n => n.tagName === "BUTTON" && n.textContent === label)[0];
    await findButton("Browse files").listeners.get("click")();
    assert.equal(findButton("Next page").disabled, false);
    assert.equal(findButton("src/service.py").classList.contains("ar-choice-wrap"), true);
    await findButton("Next page").listeners.get("click")();
    assert.equal(calls[1].cursor, "page-2");
    assert.equal(findButton("Next page").disabled, true);
    const pending = findButton("src/service.py").listeners.get("click")();
    const folder = nodes(root, n => n.tagName === "INPUT")[0];
    folder.value = "tests"; folder.listeners.get("input")();
    describe({ file: { path: "src/service.py", summary: "STALE DESCRIPTION" }, requires_refresh: false });
    await pending;
    assert.doesNotMatch(root.textContent, /STALE DESCRIPTION/);
    await findButton("Browse files").listeners.get("click")();
    assert.equal(calls[2].prefix, "tests"); assert.equal(calls[2].cursor, null);
  } finally { globalThis.document = previousDocument; }
});

test("capsule lifecycle requires a local exact review before one canonical action", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const calls = [];
    const root = buildManageGovernanceControls({
      governanceClient: { manageOrchestrator: async (payload) => { calls.push(payload); return { capsule: { status: payload.status } }; } },
      projection, makeIdentity: () => "transition-command", onCommitted: () => {}, notify: () => {}, reportError: () => {}
    });
    const controls = nodes(root, (node) => node.tagName === "BUTTON");
    const selection = nodes(root, (node) => node.tagName === "SELECT")[0];
    selection.value = "paused";
    assert.equal(controls[1].disabled, true);
    await controls[0].listeners.get("click")();
    assert.equal(controls[1].disabled, false);
    await controls[1].listeners.get("click")();
    assert.deepEqual(calls, [{ action: "transition", capsule_id: "research", status: "paused", checkpoint_id: null, command_id: "transition-command" }]);
  } finally { globalThis.document = previousDocument; }
});

test("visibility controls let a parent grant one exact direct child", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const childProjection = {
      ...projection,
      children: [{ capsule_id: "worker-one", name: "Worker one", capsule_kind: "worker" }]
    };
    const root = buildManageGovernanceControls({
      governanceClient: { manageOrchestrator: async () => ({}) },
      projection: childProjection,
      makeIdentity: (prefix) => `${prefix}-one`,
      onCommitted: () => {}, notify: () => {}, reportError: () => {}
    });
    const labels = nodes(root, (node) => node.tagName === "LABEL");
    const subjectLabel = labels.find((node) => node.textContent.includes("Subject capsule"));
    assert.ok(subjectLabel);
    const subject = nodes(subjectLabel, (node) => node.tagName === "SELECT")[0];
    assert.deepEqual(
      nodes(subject, (node) => node.tagName === "OPTION").map((option) => option.value),
      ["research", "worker-one"]
    );
  } finally { globalThis.document = previousDocument; }
});

test("process controls mount typed managed-operation and due-schedule actions", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const root = buildProcessGovernanceControls({ governanceClient: { manageOrchestrator: async () => ({}) }, projection, makeIdentity: (prefix) => `${prefix}-one`, onCommitted: () => {}, notify: () => {}, reportError: () => {} });
    assert.match(root.textContent, /Create a reviewed operation plan/);
    assert.match(root.textContent, /Run an existing operation/);
    assert.match(root.textContent, /Control one exact operation/);
    assert.match(root.textContent, /Dispatch due schedules/);
    assert.match(root.textContent, /Create a durable goal/);
    const phaseValues = nodes(root, (node) => node.tagName === "OPTION")
      .map((option) => option.value)
      .filter((value) => String(value).startsWith("operation."));
    assert.ok(phaseValues.includes("operation.repository-analysis.worker"));
    assert.ok(phaseValues.includes("operation.repository-analysis.reviewer"));
    assert.ok(!phaseValues.includes("operation.worker"));
    assert.ok(!phaseValues.includes("operation.reviewer"));
  } finally { globalThis.document = previousDocument; }
});

test("typed operation workloads require independent reviewer coverage", () => {
  const workloads = normalizeOperationWorkloads([
    { role: "worker", workloadId: "worker-one", capsuleId: "worker-capsule", routingPhase: "research.worker", prompt: "Research", dependsOn: "", maxOutputTokens: "8192" },
    { role: "reviewer", workloadId: "reviewer-one", capsuleId: "reviewer-capsule", routingPhase: "quality.reviewer", prompt: "Review", dependsOn: "worker-one", maxOutputTokens: "4096" }
  ]);
  assert.deepEqual(workloads.map((row) => [row.role, row.max_output_tokens]), [["worker", 8192], ["reviewer", 4096]]);
  assert.throws(() => normalizeOperationWorkloads([
    { role: "worker", workloadId: "worker-one", capsuleId: "worker-capsule", routingPhase: "research.worker", prompt: "Research", dependsOn: "", maxOutputTokens: "8192" },
    { role: "reviewer", workloadId: "reviewer-one", capsuleId: "reviewer-capsule", routingPhase: "quality.reviewer", prompt: "Review", dependsOn: "", maxOutputTokens: "4096" }
  ]), /must depend directly/);
});

test("self-awareness workbench mounts all guarded self-build stages", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const noop = async () => ({});
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { refreshImplementation: noop, searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop },
      initialSelfModel: { identity: { build_id: "build-one" }, runtime: { python_version: "3.14.7", virtual_environment: null, model_harness_enabled: true }, durable_state: { capsule_count: 2, application_services: { domains: [{ domain_id: "agent_harness", capability_count: 13 }] } } },
      initialImplementationStatus: { ok: true, generation: 0 }, initialSelfBuildStatus: { available: true },
      makeIdentity: () => "unused", notify: () => {}, reportError: () => {}
    });
    for (const label of ["Assess a capability gap", "Propose a sealed candidate change", "Approve and prepare", "Inspect or independently qualify", "Record an independent review", "Readiness and guardian handoff", "Read donor dispositions"]) assert.match(root.textContent, new RegExp(label));
    assert.match(root.textContent, /3\.14\.7/);
    assert.match(root.textContent, /Default venvnone/);
    assert.match(root.textContent, /Source indexnot refreshed/);
    assert.match(root.textContent, /Refresh implementation graph/);
    assert.match(root.textContent, /Original source files have not been checked/);
  } finally { globalThis.document = previousDocument; }
});

test("self-awareness shows the waiting source count and keeps filenames in collapsed details", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const path = "config/product/harness-library/recursive-phase-dispositions.json";
    const message = "1 file in your Agent Rocko folder differs from the installed app. The installed app stays as it is until a full app update. No action is needed.";
    const root = buildSelfAwarenessWorkbench({
      governanceClient: {}, initialSelfModel: {}, initialSelfBuildStatus: {},
      initialImplementationStatus: { index_state: "current for revision base", retained_source_note: `${message}\n${path}` },
    });
    const awareness = root.children[0];
    assert.ok(awareness.children.some((child) => child.tagName === "P" && child.textContent === message));
    const details = awareness.children.find((child) => child.tagName === "DETAILS" && child.textContent.includes(path));
    assert.equal(details.children[0].textContent, "Files that differ");
    assert.ok(!details.open);
    assert.equal(details.children[1].children[0].textContent, path);
    assert.ok(root.children.slice(1).every((child) => !child.textContent.includes(path)));
  } finally { globalThis.document = previousDocument; }
});

test("unknown assessment asks for a refresh and blocks proposal reuse", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const assessmentHash = "a".repeat(64);
    const guidance = "The implementation index is empty. Refresh the implementation index, then reassess.";
    const calls = [];
    let current = true;
    const root = buildSelfAwarenessWorkbench({
      governanceClient: {
        selfBuild: async (payload) => {
          calls.push(payload);
          if (payload.action === "propose") {
            return { proposal: { operation_id: "fixture" }, request_sha256: "b".repeat(64) };
          }
          if (current) return { observed_status: "absent", gap_present: true, assessment_sha256: assessmentHash };
          return { observed_status: "unknown", gap_present: false, assessment_sha256: assessmentHash, guidance };
        },
      },
      initialSelfModel: {}, initialImplementationStatus: {}, initialSelfBuildStatus: {},
      makeIdentity: () => "unused", notify: () => {}, reportError: () => {},
    });
    const panel = (title) => nodes(root, (node) => node.children.some((child) => child.textContent === title))[0];
    const action = (section, label) => nodes(section, (node) => node.tagName === "BUTTON" && node.textContent === label)[0];

    const assessment = panel("Assess a capability gap");
    const inputs = nodes(assessment, (node) => node.tagName === "INPUT");
    inputs[0].value = "assessment-1";
    inputs[1].value = "system.health";
    inputs[2].value = "requirement.health";
    const assessReview = action(assessment, "Review request");
    assessReview.listeners.get("click")();
    await action(assessment, "Run reviewed request").listeners.get("click")();

    const proposal = panel("Propose a sealed candidate change");
    nodes(proposal, (node) => node.tagName === "INPUT")[0].value = "fixture";
    action(proposal, "Review request").listeners.get("click")();
    await action(proposal, "Run reviewed request").listeners.get("click")();

    const prepare = panel("Approve and prepare this proposal");
    nodes(prepare, (node) => node.tagName === "INPUT")[0].value = "fixture-approval";
    const prepareReview = action(prepare, "Review request");
    const prepareRun = action(prepare, "Run reviewed request");
    prepareReview.listeners.get("click")();
    assert.equal(prepareRun.disabled, false);
    current = false;
    assessReview.listeners.get("click")();
    await action(assessment, "Run reviewed request").listeners.get("click")();
    await prepareRun.listeners.get("click")();
    assert.ok(prepare.textContent.includes(guidance));
    prepareReview.listeners.get("click")();
    assert.equal(prepareRun.disabled, true);
    assert.ok(assessment.textContent.includes(guidance));
    assert.equal(assessReview.disabled, false);

    const proposeReview = action(proposal, "Review request");
    const proposalButton = action(proposal, "Run reviewed request");
    proposeReview.listeners.get("click")();
    assert.ok(proposal.textContent.includes(guidance));
    assert.equal(proposalButton.disabled, true);
    nodes(proposal, (node) => node.tagName === "INPUT")[2].value = assessmentHash;
    proposeReview.listeners.get("click")();
    assert.equal(proposalButton.disabled, true);
    assert.deepEqual(calls.map((payload) => payload.action), ["assess", "propose", "assess"]);
  } finally { globalThis.document = previousDocument; }
});

test("manual patch proposal keeps its edits when hashing add/replace content", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const failures = [];
    const noop = async () => ({});
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { refreshImplementation: noop, searchImplementation: noop, qualifiedSkills: noop, donorFeatureDispositions: noop, selfBuild: noop },
      initialSelfModel: {}, initialImplementationStatus: {}, initialSelfBuildStatus: {},
      makeIdentity: () => "unused", notify: () => {}, reportError: (context, error) => failures.push([context, error])
    });
    const section = nodes(root, (node) => node.children.some((child) => child.textContent === "Propose a sealed candidate change"))[0];
    const changes = nodes(section, (node) => node.tagName === "TEXTAREA")[0];
    const patch = { path: "src/agent_rocko/example.py", action: "patch",
      expected_before_sha256: "a".repeat(64), edits: [{ old: "before", new: "after" }] };
    changes.value = JSON.stringify([patch]);
    const hashButton = nodes(section, (node) => node.tagName === "BUTTON" && node.textContent === "Hash content")[0];
    await hashButton.listeners.get("click")();
    assert.deepEqual(JSON.parse(changes.value), [patch]);
    assert.deepEqual(failures, []);
  } finally { globalThis.document = previousDocument; }
});

test("readiness shows pending and blocked feedback with exact evidence folded", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new FakeNode(tag) };
  try {
    let settle;
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { selfBuild: () => new Promise((resolve) => { settle = resolve; }) },
      initialSelfModel: {}, initialImplementationStatus: {}, initialSelfBuildStatus: {},
      makeIdentity: () => "unused", notify: () => { throw new Error("No toast needed"); }, reportError: () => {}
    });
    const section = nodes(root, (n) => n.children.some((c) => c.textContent === "Readiness and guardian handoff"))[0];
    const candidate = nodes(section, (n) => n.tagName === "INPUT")[0];
    candidate.value = "candidate-test";
    const button = nodes(section, (n) => n.tagName === "BUTTON" && n.textContent === "Check readiness")[0];
    const pending = button.listeners.get("click")();
    assert.equal(button.disabled, true);
    assert.equal(candidate.disabled, true);
    assert.match(section.textContent, /Checking source review and retained-data formats/);
    settle({source_candidate_qualified: true, ready_for_installed_promotion: false,
      retained_data_admission: {compatible: false, blockers: [{reason: "missing_or_oversized_candidate_declaration"}]}});
    await pending;
    assert.equal(button.disabled, false);
    assert.equal(candidate.disabled, false);
    assert.match(section.textContent, /Handoff blocked/);
    const details = nodes(section, (n) => n.tagName === "DETAILS")[0];
    assert.notEqual(details.open, true);
    assert.match(details.textContent, /missing_or_oversized_candidate_declaration/);
  } finally { globalThis.document = previous; }
});

test("donor verification shows pending, verified and failure feedback without duplicate reads", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    let settle;
    let calls = 0;
    const errors = [];
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { verifyDonorSources: () => {
        calls += 1;
        return new Promise((resolve, reject) => { settle = { resolve, reject }; });
      } }, initialSelfModel: { runtime: {}, durable_state: { donor_source_verification: { status: "not_checked" } } },
      initialImplementationStatus: { ok: true, generation: 0 }, initialSelfBuildStatus: { available: true },
      makeIdentity: () => "unused", reportError: (...error) => errors.push(error)
    });
    const control = nodes(root, node => node.tagName === "BUTTON" && node.textContent === "Verify original source files")[0];
    const feedback = nodes(root, node => node.attributes.get("role") === "status")[0];
    assert.equal(calls, 0);
    const pending = control.listeners.get("click")();
    assert.equal(control.disabled, true);
    assert.equal(feedback.attributes.get("aria-busy"), "true");
    assert.match(feedback.textContent, /Checking original source files/);
    await control.listeners.get("click")();
    assert.equal(calls, 1);
    settle.resolve({ runtime: {}, durable_state: { donor_source_verification: { status: "verified" } } });
    await pending;
    assert.equal(control.disabled, false);
    assert.equal(feedback.attributes.get("aria-busy"), "false");
    assert.match(feedback.textContent, /Original source files verified/);
    const failed = control.listeners.get("click")();
    settle.reject(new Error("request expired"));
    await failed;
    assert.match(feedback.textContent, /Verification incomplete/);
    assert.doesNotMatch(feedback.textContent, /sources verified/);
    assert.equal(control.disabled, false);
    assert.equal(errors.length, 1);
  } finally { globalThis.document = previousDocument; }
});

function reminderFixture() {
  const calls = [];
  const root = buildProcessGovernanceControls({
    governanceClient: new GovernanceClient({ invoke: async (_path, options) => { calls.push(options.body); return {}; } }),
    projection: { ...projection, goals: [{ goal_id: "goal-one", state: "active" }],
      schedules: [{ schedule_id: "repeat-one", schedule_kind: "interval", interval_ns: "60000000001",
        next_due_at_ns: "1790000000123456789", enabled: false }] },
    makeIdentity: prefix => `${prefix}-one`, onCommitted() {}, notify() {}, reportError(_context, error) { throw error; }
  });
  const section = title => nodes(root, n => n.tagName === "SECTION" && n.children.some(c => c.tagName === "H3" && c.textContent === title))[0];
  const control = (root, label) => nodes(root, n => n.attributes.get("aria-label") === label)[0];
  const commit = async root => {
    const controls = nodes(root, n => n.tagName === "BUTTON");
    controls[0].listeners.get("click")();
    assert.equal(controls[1].disabled, false, root.textContent);
    await controls[1].listeners.get("click")();
  };
  return { root, calls, section, control, commit };
}

test("reminder edits preserve exact stored nanoseconds and optional interval contract", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const f = reminderFixture(), edit = f.section("Edit reminder");
    assert.equal(f.control(edit, "Next due (epoch ns)").value, "1790000000123456789");
    assert.equal(f.control(edit, "Repeat interval (seconds)").value, "60.000000001");
    f.control(edit, "Reminder state").value = "true";
    await f.commit(edit);
    assert.deepEqual(f.calls, [{ action: "update_schedule", schedule_id: "repeat-one", interval_ns: "60000000001",
      next_due_at_ns: "1790000000123456789", enabled: true, command_id: "schedule-update-one" }]);
  } finally { globalThis.document = previous; }
});

test("calendar changes retain sub-millisecond precision and exact edits stay exact", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const f = reminderFixture(), edit = f.section("Edit reminder");
    const calendar = f.control(edit, "Next due"), exact = f.control(edit, "Next due (epoch ns)");
    calendar.value = "2026-10-03T12:34:56.789";
    calendar.listeners.get("input")();
    assert.equal(exact.value, (BigInt(new Date(calendar.value).getTime()) * 1000000n + 456789n).toString());
    exact.value = "9223372036854775807"; exact.listeners.get("input")();
    await f.commit(edit);
    assert.equal(f.calls[0].next_due_at_ns, "9223372036854775807");
  } finally { globalThis.document = previous; }
});

test("new one-time reminders send no interval and reject empty or out-of-range dates", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const f = reminderFixture(), create = f.section("New reminder");
    f.control(create, "Schedule ID").value = "schedule-new";
    const controls = nodes(create, n => n.tagName === "BUTTON");
    for (const invalid of ["", "9223372036854775808", "1e18", "1.5", "-1"]) {
      f.control(create, "First due (epoch ns)").value = invalid;
      controls[0].listeners.get("click")();
      assert.equal(controls[1].disabled, true);
    }
    assert.equal(f.calls.length, 0);
    f.control(create, "First due (epoch ns)").value = "1790000000123456789";
    await f.commit(create);
    assert.equal(f.calls[0].interval_ns, null);
    assert.equal(f.calls[0].schedule_kind, "once");
    assert.equal(f.calls[0].next_due_at_ns, "1790000000123456789");
  } finally { globalThis.document = previous; }
});


test('Process reminder drafts retain exact and invalid input but no reviewed approval on remount', () => {
  const oldDocument = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const owner = { ...projection, goals: [{ goal_id: 'goal:one', state: 'active' }],
      schedules: [{ schedule_id: 'schedule:one', schedule_kind: 'interval', goal_id: 'goal:one',
        next_due_at_ns: '1799999999123456789', interval_ns: '1000000001', enabled: true }] };
    const options = { projection: owner, graph: { capsules: [owner.capsule] }, makeIdentity: kind => `${kind}:test`,
      governanceClient: { manageOrchestrator: () => assert.fail('Restoration cannot send') }, onCommitted() {}, notify() {}, reportError() {} };
    const root = buildProcessGovernanceControls(options);
    const byLabel = (node, title) => nodes(node, item => item.attributes.get('aria-label') === title)[0];
    const section = (node, title) => nodes(node, item => item.tagName === 'DETAILS' && item.children[0]?.textContent === title)[0];
    const edit = section(root, 'Edit reminder'); edit.open = true;
    byLabel(edit, 'Next due (epoch ns)').value = '1799999999123456799';
    byLabel(edit, 'Repeat interval (seconds)').value = '1.000000009';
    const review = nodes(edit, node => node.textContent === 'Review request')[0];
    review.listeners.get('click')();
    assert.equal(nodes(edit, node => node.textContent === 'Run reviewed request')[0].disabled, false);
    byLabel(root, 'Goal ID').value = 'not finished '; byLabel(root, 'Objective').value = 'Partial\n  notes';
    byLabel(root, 'First due (epoch ns)').value = 'not a time yet';
    const draft = JSON.parse(JSON.stringify(root.exportDraft()));
    assert.doesNotMatch(JSON.stringify(draft), /approvedSignature|reviewed_request/);
    const restored = buildProcessGovernanceControls({ ...options, initialDraft: draft });
    const restoredEdit = section(restored, 'Edit reminder');
    assert.equal(restoredEdit.open, true);
    assert.equal(byLabel(restoredEdit, 'Next due (epoch ns)').value, '1799999999123456799');
    assert.equal(byLabel(restoredEdit, 'Repeat interval (seconds)').value, '1.000000009');
    assert.equal(byLabel(restored, 'First due (epoch ns)').value, 'not a time yet');
    assert.equal(byLabel(restored, 'Objective').value, 'Partial\n  notes');
    assert.equal(nodes(restoredEdit, node => node.textContent === 'Run reviewed request')[0].disabled, true);
  } finally { globalThis.document = oldDocument; }
});


for (const fails of [false, true]) test(`steering acknowledges saved direction only after authority response: failure=${fails}`, async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    let settle, sent;
    const notifications = [], errors = [];
    const root = buildProcessGovernanceControls({
      governanceClient: { manageOrchestrator: payload => {
        sent = payload;
        return new Promise((resolve, reject) => { settle = { resolve, reject }; });
      } }, projection, makeIdentity: prefix => `${prefix}-one`, onCommitted: () => {},
      notify: message => notifications.push(message), reportError: (...error) => errors.push(error)
    });
    const section = nodes(root, n => n.children.some(c => c.tagName === 'H3' && c.textContent === 'Control one exact operation'))[0];
    const field = name => nodes(section, n => n.attributes.get('aria-label') === name)[0];
    field('Operation ID').value = 'operation-one';
    field('Control').value = 'steer';
    field('Steering ID').value = 'direction-one';
    field('Steering instruction').value = 'Preserve the input order.';
    const buttons = nodes(section, n => n.tagName === 'BUTTON');
    const feedback = nodes(section, n => n.attributes.get('role') === 'status')[0];
    buttons[0].listeners.get('click')();
    const pending = buttons[1].listeners.get('click')();
    assert.equal(sent.instruction, 'Preserve the input order.');
    assert.doesNotMatch(feedback.textContent, /Direction saved/);
    assert.equal(buttons[1].disabled, true);
    if (fails) settle.reject(new Error('Authority refused the terminal operation'));
    else settle.resolve({ operation: { steering: [{ steering_id: 'direction-one' }] } });
    await pending;
    if (fails) {
      assert.match(feedback.textContent, /Authority refused/);
      assert.doesNotMatch(feedback.textContent, /Direction saved/);
      assert.equal(errors.length, 1);
    } else {
      assert.match(feedback.textContent, /Direction saved for the next dispatch/);
      assert.match(feedback.textContent, /already running may finish on earlier instructions/);
      assert.equal(errors.length, 0);
    }
    assert.deepEqual(notifications, []);
  } finally { globalThis.document = previous; }
});


test("plain chat permission label submits only the exact reviewed publish authority", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  try {
    const calls = [];
    const root = buildManageGovernanceControls({
      governanceClient: { manageOrchestrator: async payload => { calls.push(payload); return {}; } },
      projection: { ...projection, children: [{ capsule_id: "worker-one", name: "Worker one" }] },
      makeIdentity: prefix => `${prefix}-one`, onCommitted: () => {}, notify: () => {}, reportError: () => {}
    });
    const share = nodes(root, n => n.tagName === "DETAILS")
      .find(n => n.children[0]?.textContent === "Share access");
    const control = label => nodes(share, n => n.attributes.get("aria-label") === label)[0];
    control("Subject capsule").value = "worker-one";
    control("Subject capsule").dispatchEvent({ type: "change" });
    control("Grant ID").value = "grant-chat-worker";
    control("Grantee kind").value = "user";
    control("Grantee ID").value = "user";
    assert.equal(control("Scope kind").value, "capsule");
    assert.equal(control("Scope ID").value, "worker-one");
    const permissions = nodes(share, n => n.tagName === "LABEL" && n.className === "creator-check");
    assert.deepEqual(permissions.filter(n => n.children[0].checked).map(n => n.textContent), ["discover", "receive_summary"]);
    const chat = permissions.find(n => n.textContent === "Chat and publish content");
    assert.ok(chat, "Chat permission must be understandable without knowing the internal permission ID");
    assert.equal(chat.children[0].checked, false, "Sharing defaults must not silently enable chat");
    permissions.forEach(n => { n.children[0].checked = n === chat; });
    const review = nodes(share, n => n.tagName === "BUTTON" && n.textContent === "Review request")[0];
    const run = nodes(share, n => n.tagName === "BUTTON" && n.textContent === "Run reviewed request")[0];
    assert.equal(run.disabled, true);
    assert.equal(calls.length, 0);
    await review.listeners.get("click")();
    assert.equal(run.disabled, false);
    await run.listeners.get("click")();
    assert.deepEqual(calls, [{ action: "grant", grant_id: "grant-chat-worker", subject_capsule_id: "worker-one",
      grantee_kind: "user", grantee_id: "user", scope_kind: "capsule", scope_id: "worker-one",
      permissions: ["publish_content"], expires_at_ns: null, command_id: "visibility-grant-one" }]);
  } finally { globalThis.document = previousDocument; }
});

test("technical routing details are honest when the session read is unavailable", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tagName => new FakeNode(tagName) };
  try {
    const options = { governanceClient: {}, projection, makeIdentity: label => label,
      onCommitted() {}, notify() {}, reportError() {} };
    const unavailable = buildManageGovernanceControls({ ...options, routing: { available: false } });
    assert.match(unavailable.textContent, /Routing status is unavailable/);
    assert.match(unavailable.textContent, /Technical details are not filled in/);
    assert.doesNotMatch(unavailable.textContent, /Technical details are filled in automatically/);
    const ready = buildManageGovernanceControls({ ...options, routing: { available: true,
      value: { persisted_policy_sha256: "a".repeat(64), exact_policy_match: false } } });
    assert.match(ready.textContent, /Technical details are filled in automatically/);
    const fresh = buildManageGovernanceControls({ ...options, routing: { available: true,
      value: { status: "uninitialized", rebind_required: false, rebind_allowed: false, blockers: [] } } });
    assert.equal(nodes(fresh, n => n.tagName === "DETAILS")
      .some(n => n.children[0]?.textContent === "Update model routing"), false);
    assert.ok(nodes(fresh, n => n.tagName === "DETAILS")
      .some(n => n.children[0]?.textContent === "Share access"));
    const systemMismatch = buildManageGovernanceControls({ ...options, routing: { available: true,
      value: { status: "blocked", system_policy_match: false, exact_policy_match: true } } });
    assert.equal(nodes(systemMismatch, n => n.tagName === "DETAILS")
      .some(n => n.children[0]?.textContent === "Update model routing"), false);
  } finally { globalThis.document = previousDocument; }
});

test("an eligible routing update is visible without approving or applying it", () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: tagName => new FakeNode(tagName) };
  const calls = [];
  try {
    const options = { governanceClient: { manageOrchestrator: payload => calls.push(payload) }, projection,
      makeIdentity: label => label, onCommitted() {}, notify() {}, reportError() {} };
    const disclosure = value => nodes(buildManageGovernanceControls({ ...options,
      routing: { available: true, value } }), n => n.tagName === "DETAILS")
      .find(n => n.children[0]?.textContent === "Update model routing");
    const eligible = disclosure({ status: "rebind_ready", rebind_required: true, rebind_allowed: true,
      persisted_policy_sha256: "a".repeat(64) });
    assert.equal(eligible.open, true);
    assert.equal(nodes(eligible, n => n.tagName === "BUTTON" && n.textContent === "Run reviewed request")[0].disabled, true);
    assert.equal(calls.length, 0);
    assert.notEqual(disclosure({ status: "blocked", rebind_required: true, rebind_allowed: false }).open, true);
    assert.notEqual(disclosure({ status: "current", rebind_required: false, rebind_allowed: false }).open, true);
    assert.notEqual(disclosure({ status: "rebind_ready", rebind_required: true }).open, true);
  } finally { globalThis.document = previousDocument; }
});


test("application update uses exact candidate and checkpoint, then shows rollback honestly", async () => {
  const priorDocument = globalThis.document, priorTimer = globalThis.setTimeout;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  globalThis.setTimeout = () => 0;
  const calls = [];
  try {
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { applicationUpdate: async payload => {
        calls.push(payload);
        return payload ? { state: "queued" } : { state: "rolled_back", request: {} };
      } }, initialSelfModel: {}, initialImplementationStatus: {}, initialSelfBuildStatus: {},
      makeIdentity: () => "unused", reportError: () => {}
    });
    const fields = nodes(root, n => n.tagName === "INPUT");
    fields.filter(n => n.attributes.get("aria-label") === "Candidate ID").at(-1).value = "candidate-checked";
    fields.find(n => n.attributes.get("aria-label") === "Recovery checkpoint ID").value = "checkpoint-task";
    const apply = nodes(root, n => n.tagName === "BUTTON" && n.textContent === "Apply changes and restart")[0];
    await apply.listeners.get("click")();
    assert.deepEqual(calls, [{ action: "apply", candidate_id: "candidate-checked", checkpoint_id: "checkpoint-task" }]);
    assert.equal(apply.disabled, true);
    assert.match(root.textContent, /Waiting for the current task and other jobs/);
    const check = nodes(root, n => n.tagName === "BUTTON" && n.textContent === "Check update status")[0];
    await check.listeners.get("click")();
    assert.match(root.textContent, /restored the previous working code/);
    assert.equal(apply.disabled, false);
  } finally { globalThis.document = priorDocument; globalThis.setTimeout = priorTimer; }
});

test("active source backup notice is visible beside update status and clears with its source", async () => {
  const priorDocument = globalThis.document;
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  let active = true;
  try {
    const root = buildSelfAwarenessWorkbench({
      governanceClient: { applicationUpdate: async () => ({ state: "ready", ...(active ? {
        active_source: { notice: "Source changes are active. Replacing the Linux runtime will require a full recovery backup." }
      } : {}) }) }, initialSelfModel: {}, initialImplementationStatus: {}, initialSelfBuildStatus: {},
      makeIdentity: () => "unused", reportError: () => {}
    });
    const check = nodes(root, n => n.tagName === "BUTTON" && n.textContent === "Check update status")[0];
    await check.listeners.get("click")();
    const notice = nodes(root, n => n.tagName === "P" && n.textContent.startsWith("Source changes are active."))[0];
    assert.equal(notice.hidden, false);
    assert.match(root.textContent, /Ready for a qualified application update/);
    active = false;
    await check.listeners.get("click")();
    assert.equal(notice.hidden, true);
    assert.equal(notice.textContent, "");
  } finally { globalThis.document = priorDocument; }
});
