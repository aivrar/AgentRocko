import assert from "node:assert/strict";
import test from "node:test";
import { workloadEditor } from "../../src/agent_rocko/ui/governance-workspaces.js";

class FakeNode {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.listeners = new Map();
    this.attributes = new Map();
    this.dataset = {};
    this.className = "";
    this._text = "";
    this._value = undefined;
    this.disabled = false;
    this.open = false;
  }
  append(...items) {
    for (const item of items) {
      const child = item instanceof FakeNode ? item : Object.assign(new FakeNode("#text"), { textContent: item });
      child.remove();
      child.parentNode = this;
      this.children.push(child);
    }
  }
  remove() {
    if (!this.parentNode) return;
    const siblings = this.parentNode.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceChildren(...items) {
    for (const child of [...this.children]) child.remove();
    this._text = "";
    this.append(...items);
  }
  insertBefore(child, before) {
    if (child === before) return;
    child.remove();
    const index = this.children.indexOf(before);
    child.parentNode = this;
    this.children.splice(index < 0 ? this.children.length : index, 0, child);
  }
  set textContent(value) {
    this.replaceChildren();
    this._text = String(value ?? "");
  }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  get value() {
    if (this.tagName === "SELECT") {
      const options = find(this, (node) => node.tagName === "OPTION");
      return this._value === undefined ? (options[0]?.value ?? "") :
        (options.find((option) => option.value === this._value)?.value ?? "");
    }
    return this._value ?? (this.tagName === "OPTION" ? this.textContent : "");
  }
  set value(value) {
    const text = String(value);
    this._value = this.tagName === "SELECT" && !find(this, (node) => node.tagName === "OPTION" && node.value === text).length ? "" : text;
  }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === "value") this.value = value;
    if (name === "disabled") this.disabled = true;
  }
  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === "disabled") this.disabled = false;
  }
  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) ?? [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }
  dispatchEvent(event) {
    for (const listener of this.listeners.get(event.type) ?? []) listener.call(this, event);
    if (event.bubbles) this.parentNode?.dispatchEvent(event);
    return true;
  }
  click() { if (!this.disabled) this.dispatchEvent(new Event("click")); }
}

function find(root, predicate) {
  return [ ...(predicate(root) ? [root] : []), ...root.children.flatMap((child) => find(child, predicate)) ];
}
const controls = (root) => find(root, (node) => ["INPUT", "SELECT", "TEXTAREA"].includes(node.tagName));
function field(root, label) {
  const candidates = find(root, (node) => node.textContent.startsWith(label) && controls(node).length === 1);
  assert.ok(candidates.length, `Missing field: ${label}`);
  return controls(candidates.at(-1))[0];
}
function button(root, name) {
  const matches = find(root, (node) => node.tagName === "BUTTON" && node.textContent === name);
  assert.equal(matches.length, 1, `Expected one ${name} button`);
  return matches[0];
}
function cards(editor, compact = true) {
  return find(editor.root, (node) => node.tagName === "BUTTON" && node.textContent === (compact ? "Remove" : "Remove workload"))
    .map((node) => node.parentNode);
}
function capsule(id, parent, kind = "worker", status = "active") {
  return { capsule_id: id, parent_capsule_id: parent, capsule_kind: kind, status, name: id };
}
function fixture() {
  const owner = capsule("owner", "root", "sub_orchestrator");
  return {
    projection: { capsule: owner, children: [] },
    graph: { capsules: [owner, capsule("worker", "owner"), capsule("reviewer", "owner", "reviewer")] }
  };
}
function setup(t, options = { compact: true }, data = fixture()) {
  return setupWithOptions(t, options, data);
}
function setupWithOptions(t, options, data = fixture()) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, "document");
  Object.defineProperty(globalThis, "document", { configurable: true, value: { createElement: (tag) => new FakeNode(tag) } });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "document", previous);
    else delete globalThis.document;
  });
  return workloadEditor(data.projection, data.graph, options);
}
function optionValues(select) { return find(select, (node) => node.tagName === "OPTION").map((node) => node.value); }
function inside(node, ancestor) {
  for (let current = node; current; current = current.parentNode) if (current === ancestor) return true;
  return false;
}

test('repository location and review specialties preserve exact selected phases', (t) => {
  const editor = setup(t), [worker, reviewer] = cards(editor);
  const workerPhase = field(worker, 'Phase'), reviewPhase = field(reviewer, 'Phase');
  const expected = {
    'operation.repository-locate.worker': 'Find code',
    'operation.persistence.reviewer': 'State and recovery',
    'operation.ui-ux.reviewer': 'UI and accessibility'
  };
  for (const [phase, label] of Object.entries(expected)) {
    const picker = phase.endsWith('.reviewer') ? reviewPhase : workerPhase;
    assert.equal(find(picker, node => node.tagName === 'OPTION' && node.value === phase)[0].textContent, label);
  }
  workerPhase.value = 'operation.repository-locate.worker';
  field(worker, 'Assignment').value = 'Locate the canonical state reader.';
  field(reviewer, 'Assignment').value = 'Review supplied boundary evidence.';
  for (const phase of ['operation.persistence.reviewer', 'operation.ui-ux.reviewer']) {
    reviewPhase.value = phase;
    const rows = editor.value();
    assert.equal(rows[0].routing_phase, 'operation.repository-locate.worker');
    assert.equal(rows[1].routing_phase, phase);
    assert.deepEqual(rows[1].depends_on, [rows[0].workload_id]);
    assert.equal(optionValues(workerPhase).includes(phase), false);
  }
});

test("manual reasoning uses the exact no-tool phase and keeps independent review", (t) => {
  const editor = setup(t);
  const [worker, reviewer] = cards(editor);
  const phase = field(worker, "Phase");
  const option = find(phase, (node) => node.tagName === "OPTION" && node.value === "operation.reasoning.worker")[0];
  assert.equal(option.textContent, "Reasoning · No tools");
  phase.value = option.value;
  field(worker, "Assignment").value = "Compute 6*7 from supplied inputs.";
  field(reviewer, "Assignment").value = "Independently verify the answer.";
  const result = editor.value();
  assert.equal(result[0].routing_phase, "operation.reasoning.worker");
  assert.deepEqual(result[1].depends_on, [result[0].workload_id]);
  assert.equal(optionValues(field(reviewer, "Phase")).includes("operation.reasoning.worker"), false);
});

test("manual team coordination follows the selected agent's current child authority", (t) => {
  const data = fixture();
  const director = { ...capsule("director", "owner", "sub_orchestrator"),
    can_create_children: true, max_descendant_depth: 1, capability_ids: ["orchestrators.manage"] };
  data.graph.capsules.push(director);
  const editor = setup(t, { compact: true }, data);
  const [worker, reviewer] = cards(editor);
  const phase = field(worker, "Phase");
  const teamOption = find(phase, (node) => node.tagName === "OPTION" && node.value === "operation.orchestration.worker")[0];
  assert.ok(teamOption);
  assert.equal(teamOption.disabled, true);
  assert.match(teamOption.textContent, /choose a coordinator/);
  assert.equal(optionValues(field(reviewer, "Phase")).includes("operation.orchestration.worker"), false);
  field(worker, "Agent").value = "director";
  field(worker, "Agent").dispatchEvent(new Event("change"));
  assert.equal(teamOption.disabled, false);
  assert.equal(teamOption.textContent, "Coordinate a team");
  phase.value = "operation.orchestration.worker";
  field(worker, "Assignment").value = "Create a reviewed child team.";
  field(reviewer, "Assignment").value = "Review the returned evidence.";
  assert.equal(editor.value()[0].routing_phase, "operation.orchestration.worker");
  assert.equal(editor.value()[0].capsule_id, "director");

  // A refreshed grant loss must invalidate the assignment without silently
  // changing the user's selected phase or sending any request.
  editor.updateScope(data.projection, { capsules: data.graph.capsules.map((item) =>
    item.capsule_id === "director" ? { ...item, capability_ids: [] } : item) });
  assert.equal(phase.value, "operation.orchestration.worker");
  assert.equal(teamOption.disabled, true);
  assert.throws(() => editor.value(), /permission to create child agents/);
});

test("manual build stages preserve separate agents and both reviewer dependencies", (t) => {
  const data = fixture();
  data.graph.capsules.push(capsule("author", "owner", "sub_orchestrator"));
  const editor = setup(t, { compact: true }, data);
  button(editor.root, "Add worker").click();
  const rows = cards(editor);
  const author = rows.find(row => field(row, "Task ID").value === "worker-1");
  const validator = rows.find(row => field(row, "Task ID").value === "worker-2");
  const reviewer = rows.find(row => field(row, "Task ID").value === "reviewer-1");
  field(author, "Agent").value = "author";
  field(author, "Phase").value = "operation.repository-author.worker";
  field(author, "Assignment").value = "Prepare the candidate and return its ID.";
  field(validator, "Phase").value = "operation.repository-validation.worker";
  field(validator, "Dependencies").value = "worker-1";
  field(validator, "Assignment").value = "Qualify the handed-off candidate.";
  field(reviewer, "Dependencies").value = "worker-1 worker-2";
  field(reviewer, "Assignment").value = "Review the exact candidate and saved checks.";
  const result = editor.value();
  assert.equal(result.find(row => row.workload_id === "worker-1").routing_phase, "operation.repository-author.worker");
  assert.equal(result.find(row => row.workload_id === "worker-2").routing_phase, "operation.repository-validation.worker");
  assert.deepEqual(result.find(row => row.workload_id === "reviewer-1").depends_on, ["worker-1", "worker-2"]);
  assert.ok(optionValues(field(author, "Phase")).includes("operation.repository-self-build.worker"));
  assert.equal(optionValues(field(reviewer, "Phase")).includes("operation.repository-author.worker"), false);
});

for (const invalid of [{ can_create_children: false }, { max_descendant_depth: 0 }]) {
  test(`manual coordination refuses missing child authority ${JSON.stringify(invalid)}`, (t) => {
    const data = fixture();
    data.graph.capsules[1] = { ...capsule("worker", "owner", "sub_orchestrator"),
      can_create_children: true, max_descendant_depth: 1, capability_ids: ["orchestrators.manage"], ...invalid };
    const editor = setup(t, { compact: true }, data);
    const [worker] = cards(editor);
    field(worker, "Phase").value = "operation.orchestration.worker";
    assert.throws(() => editor.value(), /permission to create child agents/);
  });
}

 test("compact rows expose Agent and Assignment while closed Options retain advanced values", (t) => {
  const editor = setup(t);
  const rows = cards(editor);
  assert.equal(rows.length, 2);
  rows.forEach((row, index) => {
    const details = find(row, (node) => node.tagName === "DETAILS");
    assert.equal(details.length, 1);
    assert.equal(details[0].open, false);
    assert.equal(find(details[0], (node) => node.tagName === "SUMMARY")[0].textContent, "Options");
    for (const label of ["Agent", "Assignment"]) assert.equal(inside(field(row, label), details[0]), false);
    for (const label of ["Task ID", "Phase", "Output limit", "Dependencies"]) assert.equal(inside(field(row, label), details[0]), true);
    assert.equal(field(row, "Task ID").value, index ? "reviewer-1" : "worker-1");
    assert.equal(field(row, "Output limit").value, index ? "4096" : "8192");
    assert.equal(field(row, "Dependencies").value, index ? "worker-1" : "");
    assert.ok(field(row, "Phase").value.endsWith(index ? ".reviewer" : ".worker"));
    field(row, "Output limit").value = "1234";
    details[0].open = true;
    assert.equal(field(row, "Output limit").value, "1234");
  });
});

test("default legacy mode retains its six field labels and values", (t) => {
  const editor = setupWithOptions(t, undefined);
  const rows = cards(editor, false);
  assert.equal(rows.length, 2);
  for (const [index, row] of rows.entries()) {
    for (const label of ["Task ID", "Agent", "Routing phase", "Maximum output tokens", "Prompt", "Depends on workload IDs"]) field(row, label);
    assert.equal(find(row, (node) => node.tagName === "DETAILS").length, 0);
    assert.equal(field(row, "Task ID").value, index ? "reviewer-1" : "worker-1");
    assert.equal(field(row, "Agent").value, index ? "reviewer" : "worker");
  }
});

test("agent choices are active descendants with role isolation and bounded ancestry", (t) => {
  const data = fixture();
  data.graph.capsules.push(
    capsule("sub", "owner", "sub_orchestrator"), capsule("grandchild", "sub"),
    capsule("sibling", "root"), capsule("foreign-review", "sibling", "reviewer"),
    capsule("inactive", "owner", "worker", "paused"),
    capsule("inactive-review", "owner", "reviewer", "completed"),
    capsule("cycle-a", "cycle-b"), capsule("cycle-b", "cycle-a"),
    capsule("orphan", "missing"), capsule("verifier", "owner", "verifier")
  );
  let parent = "owner";
  for (let index = 1; index <= 33; index += 1) {
    const id = `deep-${index}`;
    data.graph.capsules.push(capsule(id, parent, index === 33 ? "worker" : "verifier"));
    parent = id;
  }
  const editor = setup(t, { compact: true }, data);
  const [worker, reviewer] = cards(editor);
  assert.deepEqual(optionValues(field(worker, "Agent")).sort(), ["grandchild", "sub", "worker"]);
  assert.deepEqual(optionValues(field(reviewer, "Agent")), ["reviewer"]);
});

test("deleted task IDs are not reused and edited collisions are skipped", (t) => {
  const editor = setup(t);
  button(cards(editor)[0], "Remove").click();
  button(editor.root, "Add worker").click();
  let worker = cards(editor).at(-1);
  assert.equal(field(worker, "Task ID").value, "worker-2");
  field(worker, "Task ID").value = "worker-3";
  button(editor.root, "Add worker").click();
  assert.equal(field(cards(editor).at(-1), "Task ID").value, "worker-4");
  const ids = cards(editor).map((row) => field(row, "Task ID").value);
  assert.equal(new Set(ids).size, ids.length);
  button(cards(editor)[0], "Remove").click();
  button(editor.root, "Add reviewer").click();
  assert.equal(field(cards(editor).at(-1), "Task ID").value, "reviewer-2");
});

test("64-row cap disables both Add buttons, guards direct dispatch, and releases on removal", (t) => {
  const editor = setup(t);
  const worker = button(editor.root, "Add worker");
  const reviewer = button(editor.root, "Add reviewer");
  for (let index = 2; index < 64; index += 1) worker.click();
  assert.equal(cards(editor).length, 64);
  assert.equal(worker.disabled, true);
  assert.equal(reviewer.disabled, true);
  worker.dispatchEvent(new Event("click"));
  reviewer.dispatchEvent(new Event("click"));
  assert.equal(cards(editor).length, 64);
  const removed = cards(editor).at(-1);
  button(removed, "Remove").click();
  assert.equal(removed.parentNode, null);
  assert.equal(cards(editor).length, 63);
  assert.equal(worker.disabled, false);
  assert.equal(reviewer.disabled, false);
  reviewer.click();
  assert.equal(cards(editor).length, 64);
  assert.equal(worker.disabled, true);
  assert.equal(reviewer.disabled, true);
});

test("value normalizes edits and enforces direct independent coverage", (t) => {
  const editor = setup(t);
  const [worker, reviewer] = cards(editor);
  field(worker, "Task ID").value = "build";
  field(worker, "Assignment").value = "Produce the bounded artifact.";
  field(worker, "Output limit").value = "2048";
  field(reviewer, "Task ID").value = "check";
  field(reviewer, "Assignment").value = "Check the artifact against the criteria.";
  field(reviewer, "Output limit").value = "1024";
  field(reviewer, "Dependencies").value = " build ";
  const phases = [worker, reviewer].map((row) => {
    const select = field(row, "Phase");
    const options = optionValues(select);
    assert.ok(options.length);
    select.value = options.at(-1);
    return select.value;
  });
  assert.deepEqual(editor.value(), [
    { workload_id: "build", capsule_id: "worker", role: "worker", routing_phase: phases[0],
      prompt: "Produce the bounded artifact.", depends_on: [], max_output_tokens: 2048 },
    { workload_id: "check", capsule_id: "reviewer", role: "reviewer", routing_phase: phases[1],
      prompt: "Check the artifact against the criteria.", depends_on: ["build"], max_output_tokens: 1024 }
  ]);
  for (const dependency of ["", "missing", "check"]) {
    field(reviewer, "Dependencies").value = dependency;
    assert.throws(() => editor.value(), TypeError);
  }
  field(reviewer, "Dependencies").value = "build";
  button(editor.root, "Add worker").click();
  const second = cards(editor).at(-1);
  field(second, "Assignment").value = "Produce another artifact.";
  field(second, "Dependencies").value = "build";
  assert.throws(() => editor.value(), TypeError);
  const secondId = field(second, "Task ID").value;
  field(reviewer, "Dependencies").value = `build, ${secondId}`;
  const plan = editor.value();
  assert.deepEqual(plan[1].depends_on, ["build", secondId]);
  assert.deepEqual(plan[2].depends_on, ["build"]);
  field(second, "Output limit").value = "0";
  assert.throws(() => editor.value(), TypeError);
});

test("missing eligible agents cannot yield a saved valid plan", (t) => {
  const data = fixture();
  data.graph.capsules = [data.projection.capsule, capsule("foreign", "elsewhere")];
  const editor = setup(t, { compact: true }, data);
  for (const row of cards(editor)) {
    const agent = field(row, "Agent");
    assert.deepEqual(optionValues(agent), [""]);
    assert.equal(agent.value, "");
    field(row, "Assignment").value = "A nonempty assignment.";
    agent.value = "foreign";
    assert.equal(agent.value, "");
  }
  assert.throws(() => editor.value(), { message: "Choose an available agent for task worker-1." });
});

function editDraft(editor) {
  const rows = cards(editor);
  assert.equal(rows.length, 2);
  for (const [index, row] of rows.entries()) {
    field(row, "Task ID").value = index ? "verify-draft" : "build-draft";
    field(row, "Assignment").value = index ? "Review the saved draft." : "Build the saved draft.";
    field(row, "Output limit").value = index ? "1024" : "2048";
    const phase = field(row, "Phase");
    phase.value = optionValues(phase).at(-1);
    field(row, "Dependencies").value = index ? "build-draft" : "";
  }
  return editor.value();
}

function captureDraft(editor) {
  return cards(editor).map((card) => ({
    card,
    fields: controls(card).map((node) => ({ node, value: node.value })),
    options: find(card, (node) => node.tagName === "DETAILS")[0]
  }));
}

function assertDraftRetained(editor, draft) {
  assert.deepEqual(cards(editor), draft.map((row) => row.card));
  for (const row of draft) {
    assert.equal(find(row.card, (node) => node.tagName === "DETAILS")[0], row.options);
    assert.deepEqual(controls(row.card), row.fields.map((entry) => entry.node));
    for (const entry of row.fields) assert.equal(entry.node.value, entry.value);
  }
}

test("scope refresh adds descendants and renames agents while preserving draft controls", (t) => {
  const data = fixture();
  const editor = setup(t, { compact: true }, data);
  const plan = editDraft(editor);
  const draft = captureDraft(editor);
  draft[0].options.open = true;
  const nextGraph = structuredClone(data.graph);
  nextGraph.capsules.find((item) => item.capsule_id === "worker").name = "Renamed worker";
  nextGraph.capsules.push(capsule("new-sub", "owner", "sub_orchestrator"), capsule("new-grandchild", "new-sub"));
  editor.updateScope(data.projection, nextGraph);
  assertDraftRetained(editor, draft);
  assert.equal(draft[0].options.open, true);
  assert.equal(draft[1].options.open, false);
  const agent = field(draft[0].card, "Agent");
  assert.deepEqual(optionValues(agent).sort(), ["new-grandchild", "new-sub", "worker"]);
  assert.match(find(agent, (node) => node.tagName === "OPTION" && node.value === "worker")[0].textContent, /Renamed worker/);
  assert.equal(agent.value, "worker");
  assert.deepEqual(editor.value(), plan);
});

for (const change of ["revoked", "moved", "paused"]) {
  test(`${change} agent remains unavailable until the user selects a replacement`, (t) => {
    const data = fixture();
    const editor = setup(t, { compact: true }, data);
    const plan = editDraft(editor);
    const draft = captureDraft(editor);
    const nextGraph = structuredClone(data.graph);
    const worker = nextGraph.capsules.find((item) => item.capsule_id === "worker");
    if (change === "revoked") nextGraph.capsules = nextGraph.capsules.filter((item) => item !== worker);
    if (change === "moved") worker.parent_capsule_id = "foreign-owner";
    if (change === "paused") worker.status = "paused";
    nextGraph.capsules.push(capsule("replacement", "owner"));
    editor.updateScope(data.projection, nextGraph);
    assertDraftRetained(editor, draft);
    const agent = field(draft[0].card, "Agent");
    assert.equal(agent.value, "worker");
    assert.deepEqual(optionValues(agent), ["worker", "replacement"]);
    const unavailable = find(agent, (node) => node.tagName === "OPTION" && node.value === "worker");
    assert.equal(unavailable.length, 1);
    assert.equal(unavailable[0].disabled, true);
    assert.match(unavailable[0].textContent, /^Unavailable.*worker$/);
    assert.throws(() => editor.value(), { message: "Choose an available agent for task build-draft." });
    agent.value = "replacement";
    agent.dispatchEvent(new Event("input", { bubbles: true }));
    assert.deepEqual(editor.value(), [{ ...plan[0], capsule_id: "replacement" }, plan[1]]);
  });
}

test("owner change rejects atomically and leaves previous choices and draft valid", (t) => {
  const data = fixture();
  const editor = setup(t, { compact: true }, data);
  const plan = editDraft(editor);
  const draft = captureDraft(editor);
  const previousOptions = draft.map((row) => find(field(row.card, "Agent"), (node) => node.tagName === "OPTION"));
  const foreignOwner = capsule("other-owner", "root", "sub_orchestrator");
  assert.throws(() => editor.updateScope({ capsule: foreignOwner, children: [] }, {
    capsules: [foreignOwner, capsule("foreign-worker", "other-owner")]
  }), { message: "Assignment scope cannot change to another owner." });
  assertDraftRetained(editor, draft);
  for (const [index, row] of draft.entries()) {
    const current = find(field(row.card, "Agent"), (node) => node.tagName === "OPTION");
    assert.equal(current.length, previousOptions[index].length);
    current.forEach((option, i) => assert.equal(option, previousOptions[index][i]));
  }
  assert.deepEqual(editor.value(), plan);
});

test("scope refresh without a graph uses updated projection children", (t) => {
  const data = fixture();
  data.projection.children = data.graph.capsules.slice(1);
  data.graph = undefined;
  const editor = setup(t, { compact: true }, data);
  const plan = editDraft(editor);
  const draft = captureDraft(editor);
  const nextProjection = structuredClone(data.projection);
  nextProjection.children.push(capsule("child-added", "owner"));
  nextProjection.children.find((item) => item.capsule_id === "reviewer").name = "Updated reviewer";
  editor.updateScope(nextProjection);
  assertDraftRetained(editor, draft);
  assert.deepEqual(optionValues(field(draft[0].card, "Agent")), ["worker", "child-added"]);
  const reviewOption = find(field(draft[1].card, "Agent"), (node) => node.tagName === "OPTION")[0];
  assert.match(reviewOption.textContent, /Updated reviewer/);
  assert.deepEqual(editor.value(), plan);
  nextProjection.children = nextProjection.children.filter((item) => item.capsule_id !== "worker");
  editor.updateScope(nextProjection);
  assert.equal(field(draft[0].card, "Agent").value, "worker");
  assert.throws(() => editor.value(), { message: "Choose an available agent for task build-draft." });
  field(draft[0].card, "Agent").value = "child-added";
  assert.deepEqual(editor.value(), [{ ...plan[0], capsule_id: "child-added" }, plan[1]]);
});


test('host tests preserve exact multiline, whitespace and empty argv through draft and revision', t => {
  const editor = setup(t, {compact:true, allowHostTests:true});
  const [worker, reviewer] = cards(editor);
  field(worker, 'Assignment').value = 'Run the exact granted test.';
  field(reviewer, 'Assignment').value = 'Review test evidence.';
  const toggle = field(worker, 'Run granted tests without a model');
  assert.ok(optionValues(field(reviewer, 'Phase')).includes('operation.repository-tool.reviewer'));
  field(reviewer, 'Phase').value = 'operation.repository-tool.reviewer';
  let changed = 0; editor.root.addEventListener('input', () => { changed++; });
  toggle.checked = true; toggle.dispatchEvent(new Event('change'));
  const expected = {runtime:'python', arguments:['-c', "print('a')\nprint('b')\r\n", ' ', ''], timeout_seconds:5};
  while (find(worker, n => n.tagName === 'BUTTON' && n.textContent === 'Remove argument').length < expected.arguments.length) {
    button(worker, 'Add Python argument').click();
  }
  assert.ok(changed >= expected.arguments.length - 1, 'Adding an argument invalidates the reviewed draft');
  expected.arguments.forEach((value, index) => { field(worker, `Python argument ${index+1}`).value = value; });
  field(worker, 'Test timeout (seconds)').value = '5';
  assert.deepEqual(editor.value()[0].test_command, expected);
  assert.equal(field(worker, 'Phase').disabled, true);
  assert.equal(field(worker, 'Output limit').disabled, true);
  const restored = setup(t, {compact:true, allowHostTests:true, initialDraft:editor.exportDraft()});
  assert.deepEqual(restored.value(), editor.value());
  restored.loadWorkloads(editor.value());
  assert.deepEqual(restored.value(), editor.value());
  field(worker, 'Python argument 1').value = 'bad\0argument';
  assert.throws(() => editor.value(), /without NUL/);
  toggle.checked = false; toggle.dispatchEvent(new Event('change'));
  assert.equal('test_command' in editor.value()[0], false);
});
