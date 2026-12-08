import test from 'node:test';
import assert from 'node:assert/strict';
import { createWorkflowPanel } from '../../src/agent_rocko/ui/orchestration-workflow-panel.js';
import { GovernanceClient } from '../../src/agent_rocko/ui/governance-client.js';
import { FirstPartyApplicationClient } from '../../src/agent_rocko/ui/application-client.js';

const walk = (node, predicate) => [...(predicate(node) ? [node] : []), ...node.children.flatMap((child) => walk(child, predicate))];
class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parentNode = null;
    this.listeners = new Map(); this.attributes = new Map(); this.dataset = {}; this.style = {};
    this._text = ''; this._value = undefined; this.disabled = false; this.hidden = false;
    this.checked = false; this.open = false; this.required = false; this.selected = false;
  }
  get parentElement() { return this.parentNode; }
  remove() {
    if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1);
    this.parentNode = null;
  }
  append(...items) {
    for (const item of items) {
      const child = item instanceof Node ? item : Object.assign(new Node('#text'), { textContent: item });
      child.remove(); child.parentNode = this; this.children.push(child);
    }
  }
  replaceChildren(...items) { for (const child of [...this.children]) child.remove(); this._text = ''; this.append(...items); }
  set textContent(value) { this.replaceChildren(); this._text = String(value ?? ''); }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(''); }
  get options() { return walk(this, (node) => node.tagName === 'OPTION'); }
  get value() {
    if (this.tagName === 'SELECT') {
      if (this._value !== undefined) return this.options.find((option) => option.value === this._value)?.value ?? '';
      return (this.options.find((option) => option.selected) ?? this.options.find((option) => !option.disabled))?.value ?? '';
    }
    return this._value ?? (this.tagName === 'OPTION' ? this.textContent : '');
  }
  set value(value) {
    this._value = String(value);
    if (this.tagName === 'SELECT') {
      if (!this.options.some((option) => option.value === this._value)) this._value = '';
      for (const option of this.options) option.selected = option.value === this._value;
    }
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(type, fn) { const set = this.listeners.get(type) ?? new Set(); set.add(fn); this.listeners.set(type, set); }
  removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn); }
  dispatchEvent(event) {
    for (const fn of [...(this.listeners.get(event.type) ?? [])]) fn.call(this, event);
    if (event.bubbles) this.parentNode?.dispatchEvent(event);
    return !event.defaultPrevented;
  }
  get blocked() { for (let node = this; node; node = node.parentNode) if (node.disabled) return true; return false; }
  click() { if (!this.blocked) this.dispatchEvent(new Event('click')); }
  get elements() { return walk(this, (node) => ['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON', 'FIELDSET'].includes(node.tagName)); }
  get willValidate() { return ['INPUT', 'SELECT', 'TEXTAREA'].includes(this.tagName) && !this.blocked && this.type !== 'checkbox'; }
  checkValidity() {
    if (!this.willValidate) return true;
    if (this.required && !this.value) return false;
    if (this.type !== 'number' || this.value === '') return true;
    const number = Number(this.value), minimum = Number(this.min ?? 0), step = Number(this.step ?? 1);
    return Number.isFinite(number) && (this.min === undefined || number >= minimum) &&
      (this.max === undefined || number <= Number(this.max)) && Number.isInteger((number - minimum) / step);
  }
  reportValidity() { this.reported = true; return this.tagName === 'FORM' ? this.elements.every((node) => node.checkValidity()) : this.checkValidity(); }
  focus() { document.activeElement = this; }
}
const one = (root, predicate) => { const found = walk(root, predicate); assert.equal(found.length, 1); return found[0]; };
const buttons = (root, title) => walk(root, (node) => node.tagName === 'BUTTON' && node.textContent === title);
const button = (root, title) => one(root, (node) => node.tagName === 'BUTTON' && node.textContent === title);
const disclosure = (root, title) => one(root, (node) => node.tagName === 'DETAILS' && node.children.some((child) => child.tagName === 'SUMMARY' && child.textContent === title));
function field(root, title) {
  const candidates = walk(root, (node) => node.textContent.startsWith(title) && walk(node, (child) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(child.tagName)).length === 1);
  assert.ok(candidates.length, `Missing ${title}`);
  return one(candidates.at(-1), (node) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName));
}
const settle = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };

test('an external first-party dispatch refreshes the selected Ready workflow without idle polling', async t => {
  const f = fixture(t);
  const panel = f.make({ initialWorkflowId: 'flow:1' });
  await panel.refresh();
  assert.equal(f.timers.size, 0);
  const before = f.calls.read.length;
  f.state.read = async (_owner, id) => ({ ...result(id, { status: 'active', has_run_request: true }),
    dispatch: { state: 'running', active: true } });
  const respond = value => {
    const bytes = new TextEncoder().encode(JSON.stringify(value));
    return new Response(bytes, { headers: { 'Content-Length': String(bytes.length), 'Content-Type': 'application/json' } });
  };
  const client = new FirstPartyApplicationClient({ fetchImpl: async path => respond(path === '/api/ui/session'
    ? { schema_version: 1, session_id: `ui-${'a'.repeat(32)}`, csrf_token: 'b'.repeat(43),
      api_prefix: '/api/ui/v1', expires_at_ms: 9_000_000_000_000, idle_timeout_seconds: 900 }
    : { ok: true, result: { accepted: true } }) });
  try {
    await client.invoke('/orchestrators/actions', { method: 'POST', body: { action: 'run_workflow', workflow_id: 'flow:other' } });
    await settle(); assert.equal(f.calls.read.length, before);
    await client.invoke('/orchestrators/actions', { method: 'POST', body: { action: 'run_workflow', workflow_id: 'flow:1' } });
    await settle(); assert.equal(f.calls.read.length, before + 1);
    assert.match(panel.element.textContent, /Running/);
    assert.equal(f.timers.size, 1, 'running workflow owns one poll timer');
    panel.dispose();
    await client.invoke('/orchestrators/actions', { method: 'POST', body: { action: 'run_workflow', workflow_id: 'flow:1' } });
    await settle(); assert.equal(f.calls.read.length, before + 1);
  } finally { client.dispose(); }
});
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
const capsule = (id, kind = 'worker', parent = 'owner') => ({ capsule_id: id, capsule_kind: kind, parent_capsule_id: parent, status: 'active', name: id });
function result(id = 'flow:1', changes = {}) {
  return { workflow: { schema_version: 1, workflow_id: id, owner_capsule_id: 'owner', status: 'ready',
    resource_status: 'clear', reason: null, desired_control: 'active', has_run_request: false, revision: 0,
    policy: { max_repair_rounds: 2, max_workers: 4, deadline_seconds: 1800, task_list_requested: false },
    rounds: [], outputs: {}, suggested_tasks: [], task_list: null, current_operation_id: null, ...changes },
    completion: null, dispatch: { state: 'running', active: false } };
}
function page() {
  return { workflows: ['flow:1', 'flow:2'].map((workflow_id) => ({ workflow_id, owner_capsule_id: 'owner',
    status: 'ready', desired_control: 'active', has_run_request: false })),
    nextCursor: 'last-stream', hasMore: false, scannedCount: 2, incomplete: false, failedCount: 0 };
}
function fixture(t) {
  const saved = new Map(['document', 'setTimeout', 'clearTimeout'].map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const document = new Node('document'); document.createElement = (tag) => new Node(tag); document.visibilityState = 'visible';
  const timers = new Map(); let timerId = 0, now = 0;
  Object.defineProperty(globalThis, 'document', { configurable: true, value: document });
  globalThis.setTimeout = (fn, delay = 0) => { const id = ++timerId; timers.set(id, { fn, due: now + delay }); return id; };
  globalThis.clearTimeout = (id) => timers.delete(id);
  const panels = [], holds = [], calls = { list: [], read: [], post: [] };
  const projection = { capsule: capsule('owner', 'sub_orchestrator', 'root'), children: [] };
  const graph = { capsules: [projection.capsule, capsule('worker'), capsule('reviewer', 'reviewer')] };
  const state = { page: page(), read: async (owner, id) => result(id), post: async () => ({ accepted: true }) };
  state.list = async () => structuredClone(state.page);
  state.builds = { state: 'available', max_candidates: null, reserved_candidates: 0 };
  state.readBuilds = async () => structuredClone(state.builds);
  const buildReads = [];
  let identity = 0;
  const clients = {
    orchestratorClient: {
      listWorkflows: async (owner, options) => { calls.list.push({ owner, options }); return state.list(owner, options); },
      readWorkflow: (owner, id, options) => { calls.read.push({ owner, id, options }); return state.read(owner, id, options); },
      readWorkflowDraft: (owner, id, options) => state.readDraft(owner, id, options),
      readCampaign: (owner, id, options) => state.readCampaign(owner, id, options),
      readWorkflowBuilds: (owner, id, options) => { buildReads.push({ owner, id, options }); return state.readBuilds(owner, id, options); }
    },
    governanceClient: new GovernanceClient({ invoke: (path, options) => {
      assert.equal(path, '/orchestrators/actions');
      const body = options.body;
      calls.post.push({ body: structuredClone(body), bytes: JSON.stringify(body), options });
      return state.post(body, options);
    } })
  };
  const make = (overrides = {}) => {
    const panel = createWorkflowPanel({ ...clients, projection, graph, makeIdentity: (kind) => `${kind}:${++identity}`, ...overrides });
    panels.push(panel); return panel;
  };
  const hold = () => { const value = deferred(); holds.push(value); return value; };
  t.after(async () => {
    for (const panel of panels) panel.dispose();
    for (const value of holds) value.resolve(result());
    await settle();
    const remaining = timers.size, listeners = document.listeners.get('visibilitychange')?.size ?? 0;
    for (const [key, descriptor] of saved) { if (descriptor) Object.defineProperty(globalThis, key, descriptor); else delete globalThis[key]; }
    assert.equal(remaining, 0, 'disposed panels cancel timers');
    assert.equal(listeners, 0, 'disposed panels remove visibility listeners');
  });
  return { make, calls, state, projection, graph, document, timers, hold, buildReads,
    async tick(ms) {
      now += ms;
      const due = [...timers].filter(([, timer]) => timer.due <= now);
      for (const [id, timer] of due) if (timers.delete(id)) timer.fn();
      await settle();
    } };
}
async function view(panel, id = 'flow:1') {
  const picker = one(panel.element, (node) => node.tagName === 'SELECT' && node.attributes.get('aria-label') === 'Workflow to view');
  picker.value = id; assert.equal(picker.value, id);
  button(panel.element, 'View').click(); await settle();
}
const status = (panel) => one(panel.element, (node) => node.attributes.get('aria-label')?.startsWith('Status:')).textContent;

test('delayed workflow sends exact milliseconds once and shows scheduled controls', async (t) => {
  const f = fixture(t), panel = f.make(), gate = deferred();
  let submitted = false;
  const date = new Date(Date.now() + 60 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  const local = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const expected = new Date(local).getTime();
  f.state.read = async () => result('flow:1', submitted ? { has_run_request: true, not_before_at_ms: expected } : {});
  f.state.post = async () => { await gate.promise; submitted = true; return {}; };
  await panel.refresh(); await view(panel);
  const timing = one(panel.element, (n) => n.tagName === 'SELECT' && n.options.some((o) => o.value === 'later'));
  timing.value = 'later'; timing.dispatchEvent(new Event('change'));
  button(panel.element, 'Schedule').click();
  assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /valid future start time/);
  const start = field(panel.element, 'Start time (your local time)');
  start.value = local; start.dispatchEvent(new Event('change'));
  button(panel.element, 'Schedule').click(); button(panel.element, 'Schedule').click();
  await settle();
  assert.equal(f.calls.post.length, 1);
  assert.equal(f.calls.post[0].body.not_before_at_ms, expected);
  gate.resolve(); await settle();
  assert.equal(status(panel), 'Scheduled');
  assert.equal(button(panel.element, 'Pause').disabled, false);
  assert.equal(button(panel.element, 'Cancel').disabled, false);
  assert.match(panel.element.textContent, /original task deadline is unchanged/);
});

test('cleanup verification is explicit, single-flight, and disappears after recovery', async (t) => {
  const f = fixture(t), panel = f.make(), gate = deferred();
  let recovery = true;
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted', has_run_request: true }),
    dispatch: { state: recovery ? 'cleanup_required' : 'running', active: false,
      ...(recovery ? { recovery_required: true } : {}) } });
  f.state.post = async () => { await gate.promise; recovery = false; return {}; };
  await panel.refresh(); await view(panel);
  assert.equal(status(panel), 'Cleanup needed');
  assert.match(panel.element.textContent, /does not rerun this workflow/);
  assert.equal(f.calls.post.length, 0);
  button(panel.element, 'Verify cleanup').click();
  button(panel.element, 'Verify cleanup').click();
  assert.deepEqual(f.calls.post.map(call => call.body), [{ action: 'recover_workflow', workflow_id: 'flow:1' }]);
  assert.equal(button(panel.element, 'Verify cleanup').disabled, true);
  gate.resolve(); await settle();
  assert.equal(buttons(panel.element, 'Verify cleanup').length, 0);
  assert.equal(status(panel), 'Reviewed');
  assert.equal(f.calls.post.length, 1);
});

test('cleanup verification cannot run while the affected workflow is active', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'active', resource_status: 'active', has_run_request: true }),
    dispatch: { state: 'cleanup_required', active: true, recovery_required: true } });
  await panel.refresh(); await view(panel);
  button(panel.element, 'Verify cleanup').click();
  assert.equal(button(panel.element, 'Verify cleanup').disabled, true);
  assert.equal(f.calls.post.length, 0);
});
function assignments(panel) {
  const editors = walk(panel.element, (node) => node.className === 'governance-workload-editor');
  assert.equal(editors.length, 1);
  const rows = buttons(editors[0], 'Remove').map((remove) => remove.parentNode);
  assert.equal(rows.length, 2); return rows;
}
function draft(panel) {
  const rows = assignments(panel);
  field(rows[0], 'Assignment').value = 'Build the artifact.';
  field(rows[1], 'Assignment').value = 'Review the artifact.';
  return rows;
}
function submit(panel) { one(disclosure(panel.element, 'New workflow'), (node) => node.tagName === 'FORM').dispatchEvent(new Event('submit', { cancelable: true })); }

test('linked revision keeps a draft, selects exact review tasks and saves without running', async t => {
  const f = fixture(t), panel = f.make({ initialWorkflowId: 'flow:1' });
  await panel.refresh();
  const gate = f.hold(); f.state.readDraft = () => gate.promise;
  const rows = draft(panel);
  const workloads = rows.map((row, i) => ({workload_id:i ? 'review' : 'work',
    capsule_id:i ? 'reviewer' : 'worker', role:i ? 'reviewer' : 'worker',
    routing_phase:field(row, 'Phase').options.at(-1).value,
    prompt:i ? 'Review the revised assignment.' : 'Prepare a scoped result.',
    depends_on:i ? ['work'] : [], max_output_tokens:1024}));
  button(panel.element, 'Revise selected workflow').click();
  submit(panel); await settle(); assert.equal(f.calls.post.length, 0, 'draft loading cannot submit');
  gate.resolve({can_revise:true, workflow_id:'flow:1', owner_capsule_id:'owner', revision:3,
    workloads, policy:{...result().workflow.policy, file_scopes:{work:['logic.js']}},
    suggestions:[{suggestion_id:'a'.repeat(64),title:'Add a boundary check',reason:'The boundary was not covered.',workload_ids:['work']}]});
  await settle(); assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /Reviewed tasks: work/);
  const rationale = field(panel.element, 'Revision scope'); rationale.value = 'Cover the reviewed boundary.';
  rationale.dispatchEvent(new Event('input'));
  const accept = field(panel.element, 'Accept: Add a boundary check'); accept.checked = true;
  accept.dispatchEvent(new Event('change'));
  const saved = panel.exportState(); panel.dispose();
  const restored = f.make({initialViewState:saved});
  assert.equal(field(restored.element, 'Revision scope').value, rationale.value);
  assert.equal(field(assignments(restored)[0], 'Assignment').value, workloads[0].prompt);
  submit(restored); await settle();
  assert.equal(f.calls.post.length, 1, restored.element.textContent);
  const payload = f.calls.post[0].body;
  assert.equal(payload.action, 'create_workflow'); assert.notEqual(payload.workflow_id, 'flow:1');
    assert.deepEqual(payload.policy.file_scopes, {work:['logic.js']});
  assert.deepEqual(payload.revision_source, {workflow_id:'flow:1',revision:3,rationale:rationale.value,
    accepted_suggestions:[{suggestion_id:'a'.repeat(64),workload_id:'work'}]});
  assert.equal(payload.repeat, undefined);
});

test('inbox controls save exact filters and distinguish waiting from reviewed completion', async (t) => {
  const f = fixture(t), panel = f.make();
  for (const row of draft(panel)) {
    const phase = field(row, 'Phase'); phase.value = phase.options.at(-1).value;
  }
  const enabled = field(panel.element, 'Process inbox messages');
  enabled.checked = true; enabled.dispatchEvent(new Event('change'));
  field(panel.element, 'Inbox sender').value = 'worker';
  field(panel.element, 'After sequence').value = '12';
  field(panel.element, 'Accept question').checked = true;
  submit(panel); await settle();
  assert.equal(f.calls.post.length, 1, panel.element.textContent);
  const repeat = f.calls.post[0].body.repeat;
  assert.deepEqual(repeat, { count: 1, interval_seconds: 60,
    inbox: { sender_capsule_id: 'worker', message_types: ['assignment', 'question'], after_sequence: 12 } });
  f.state.read = async (_owner, id) => { const data = result(id, {
    has_run_request: true, repeat: { ...repeat, completed: 0, next_at_ms: null, runs: [], inputs: [] }
  }); data.dispatch.active = false; return data; };
  await panel.refresh();
  assert.equal(status(panel), 'Waiting for inbox');
  assert.match(panel.element.textContent, /0 of 1 runs reviewed/);
  assert.equal(f.calls.post.length, 1);
});

test('repeat controls retain one immutable request and link individual results', async (t) => {
  const f = fixture(t), panel = f.make();
  const rows = draft(panel);
  for (const row of rows) {
    const phase = field(row, 'Phase'); phase.value = phase.options.at(-1).value;
  }
  field(panel.element, 'Number of runs').value = '2';
  field(panel.element, 'Delay between runs (seconds)').value = '3';
  submit(panel); await settle();
  assert.equal(f.calls.post.length, 1, panel.element.textContent);
  assert.deepEqual(f.calls.post[0].body.repeat, { count: 2, interval_seconds: 3 });
  const savedId = f.calls.post[0].body.workflow_id;
  f.state.read = async (_owner, id) => result(id, id === savedId ? {
    has_run_request: true, repeat: { count: 2, completed: 1, interval_seconds: 3,
      next_at_ms: Date.now() + 3000, runs: [{ index: 1, workflow_id: 'repeat:1', status: 'accepted' }] }
  } : { status: 'accepted', repeat_parent: { workflow_id: savedId, index: 1 } });
  await panel.refresh();
  assert.match(panel.element.textContent, /1 of 2 runs reviewed/);
  button(panel.element, 'Run 1 · Reviewed').click(); await settle();
  assert.equal(f.calls.read.at(-1).id, 'repeat:1');
  button(panel.element, 'Back to series').click(); await settle();
  assert.equal(f.calls.read.at(-1).id, savedId);
  assert.equal(f.calls.post.length, 1);
});

// G4 (Source159): reviewer approval alone must not read as verified work. One fixture per test: each owns `document`.
for (const [reason, untested] of [['reviews_accepted_untested', true], ['reviews_accepted', false]]) {
  test(`a workflow accepted as ${reason} ${untested ? 'says' : 'does not say'} it ran no test stage`, async (t) => {
    const f = fixture(t), panel = f.make();
    f.state.read = async () => result('flow:1', {status:'accepted', reason, has_run_request:true});
    await panel.refresh(); await view(panel);
    assert.match(panel.element.textContent, /All required reviews passed\./);
    assert.equal(/This workflow ran no test stage of its own: it was accepted on reviewer approval\./.test(panel.element.textContent), untested, reason);
  });
}

test('a review over a limit AR enforces explains the limit, not a raw code (Source281)', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => result('flow:1', {status:'blocked', reason:'evidence_artifact_over_bound:ra', has_run_request:true});
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /One earlier task's saved output is too large for a reviewer's evidence/);
  assert.doesNotMatch(panel.element.textContent, /evidence_artifact_over_bound/);
  assert.equal(f.calls.post.length, 0);
});

test('an invalid review explains the problem and retains the exact diagnostic in a disclosure', async (t) => {
  const f = fixture(t), panel = f.make();
  const reason = 'review_or_output_invalid:review fields differ from exact v2 contract';
  f.state.read = async () => result('flow:1', {status:'blocked', reason, has_run_request:true});
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /work or review response could not be verified/);
  assert.match(panel.element.textContent, /Saved work is kept/);
  const diagnostic = disclosure(panel.element, 'Technical reason');
  assert.equal(diagnostic.open, false);
  assert.ok(diagnostic.textContent.includes(reason));
  assert.equal(f.calls.post.length, 0);
});

for (const [state, reason] of [['failed', 'workflow_deadline'], ['blocked', 'workflow_deadline'], ['blocked', 'application_deadline']]) {
test(`expired result delivery ${state}/${reason} keeps reviewed results visible without implying cancellation or retry`, async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted', outputs: { worker: {} } }),
    completion: { status: 'accepted' }, delivery: { state, reason } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /Time limit reached\. Saved results remain available\./);
  assert.match(panel.element.textContent, /1 output reference/);
  assert.doesNotMatch(panel.element.textContent, /Agent response failed|Workflow deadline|will retry/);
  assert.equal(f.timers.size, 0);
  assert.equal(f.calls.post.length, 0);
});
}
for (const reason of ['provider_timeout', 'model_failed']) {
test(`failed owner reply ${reason} preserves reviewed work and offers a fresh summary request`, async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted', outputs: { worker: {} } }),
    completion: { status: 'accepted' }, delivery: { state: 'failed', reason } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, reason === 'provider_timeout' ? /Agent response timed out/ : /Agent response failed/);
  assert.match(panel.element.textContent, /Saved workflow results remain available/);
  assert.match(panel.element.textContent, /Open Chat and send a new request to summarize them without rerunning the workflow/);
  assert.match(panel.element.textContent, /This failed reply cannot be replayed/);
  assert.match(panel.element.textContent, /1 output reference/);
  assert.doesNotMatch(panel.element.textContent, /Inspect the saved result in Chat|will retry|Retrying result delivery/);
  assert.equal(f.timers.size, 0);
  assert.equal(f.calls.post.length, 0);
});
}
for (const serviceState of ['retrying', 'failed']) {
test(`delivery service ${serviceState} shows actionable health without replay controls`, async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted', outputs: { worker: {} } }),
    completion: { status: 'accepted' }, delivery: { state: 'delivering', reason: null,
      service: { state: serviceState, retry_attempt: 2, retry_at_ms: 0, active: false,
        reason: serviceState === 'retrying' ? 'scan_retry' : 'retry_limit', error_type: 'OSError' } } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, serviceState === 'failed'
    ? /Result delivery stopped.*restart Rocko.*Saved results are retained/
    : /Retrying result delivery \(2 of 3\)/);
  assert.doesNotMatch(panel.element.textContent, /Agent is reviewing the team result/);
  assert.match(panel.element.textContent, /OSError/);
  assert.equal(f.timers.size, serviceState === 'failed' ? 0 : 1);
  assert.equal(f.calls.post.length, 0);
});
}

test('continuing campaign is opt-in and cannot also repeat', async t => {
  const f = fixture(t), panel = f.make();
  for (const row of draft(panel)) field(row, 'Phase').value = field(row, 'Phase').options.at(-1).value;
  field(panel.element, 'Continue the same plan').checked = true;
  field(panel.element, 'Version limit').value = '4';
  field(panel.element, 'Number of runs').value = '2';
  submit(panel); await settle();
  assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /cannot also repeat/);
  field(panel.element, 'Number of runs').value = '1';
  submit(panel); await settle();
  assert.equal(f.calls.post.length, 1);
  const body = f.calls.post[0].body;
  assert.deepEqual(body.campaign, {campaign_id:body.workflow_id, expected_version:0, max_versions:4});
});

test('campaign review keeps the board and refuses completion with accepted unfinished work', async t => {
  const f = fixture(t), panel = f.make({initialWorkflowId:'flow:1'});
  const rows = draft(panel).map((row, index) => ({ workload_id:field(row, 'Task ID').value,
    capsule_id:field(row, 'Agent').value, role:index === 0 ? 'worker' : 'reviewer',
    routing_phase:field(row, 'Phase').options.at(-1).value,
    prompt:field(row, 'Assignment').value, depends_on:[], max_output_tokens:512 }));
  rows[1].depends_on = [rows[0].workload_id];
  const campaign = {schema_version:1, campaign_id:'campaign:one', current_workflow_id:'flow:1',
    owner_capsule_id:'owner', version:1, max_versions:4, status:'awaiting_owner_decision',
    notify_owner:true, policy:result().workflow.policy, workloads:rows,
    suggestions:[{suggestion_id:'a'.repeat(64), title:'Required regression', reason:'Cover the boundary.', workload_ids:[rows[0].workload_id]}]};
  f.state.read = async (_owner, id) => result(id, {status:'accepted', has_run_request:true,
    campaign:{campaign_id:'campaign:one', version:1, reused_workload_ids:[]}});
  f.state.readCampaign = async () => structuredClone(campaign);
  await panel.refresh();
  button(panel.element, 'Revise selected workflow').click(); await settle();
  assert.match(panel.element.textContent, /unchecked suggestions are declined/);
  assert.equal(field(panel.element, 'Time limit (seconds)').disabled, true);
  field(panel.element, 'Revision scope').value = 'Required checks are complete; extensions excluded.';
  field(panel.element, 'Revision scope').dispatchEvent(new Event('input'));
  const accept = field(panel.element, 'Accept: Required regression');
  accept.checked = true; accept.dispatchEvent(new Event('change'));
  button(panel.element, 'Finish campaign').click(); await settle();
  assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /Accepted work needs a new reviewed version/);
  accept.checked = false; accept.dispatchEvent(new Event('change'));
  button(panel.element, 'Finish campaign').click(); await settle();
  assert.equal(f.calls.post.length, 1);
  assert.equal(f.calls.post[0].body.control, 'finish_campaign');
  assert.equal(f.calls.post[0].body.expected_version, 1);
  assert.deepEqual(f.calls.post[0].body.decisions, [{suggestion_id:'a'.repeat(64), disposition:'reject',
    rationale:'Required checks are complete; extensions excluded.'}]);
});

test('damaged records are reported without claiming healthy delivery stopped', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted' }),
    completion: { status: 'accepted' }, delivery: { state: 'delivered', reason: null,
      service: { state: 'running', active: false, skipped_record_count: 1,
        skipped_records: [{kind: 'root', id: 'stream:damaged', error_type: 'ValueError'}] } } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /1 result record\(s\) or background check\(s\) need attention/);
  assert.match(panel.element.textContent, /Other results continue to arrive/);
  assert.match(panel.element.textContent, /root: stream:damaged/);
  assert.doesNotMatch(panel.element.textContent, /restart Rocko|Result delivery stopped/);
  assert.equal(f.calls.post.length, 0);
});

test('an in-flight delivery keeps polling when another delivery stops the dispatcher', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted' }),
    completion: { status: 'accepted' }, delivery: { state: 'delivering', reason: null,
      service: { state: 'failed', active: true, reason: 'delivery_failed', error_type: 'OSError' } } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /Agent is reviewing the team result/);
  assert.doesNotMatch(panel.element.textContent, /Result delivery stopped/);
  assert.equal(f.timers.size, 1);
});

test('a saved team result opens its exact workflow even when the directory page is empty', async (t) => {
  const f = fixture(t);
  f.state.page = { ...page(), workflows: [], hasMore: true };
  f.state.read = async (_owner, id) => result(id, { status: 'accepted' });
  const panel = f.make({ initialWorkflowId: 'saved-result' });
  await panel.refresh();
  assert.equal(status(panel), 'Reviewed');
  assert.deepEqual(f.calls.read.map(({ owner, id }) => ({ owner, id })), [{ owner: 'owner', id: 'saved-result' }]);
  assert.equal(f.calls.list.length, 1, 'opening an exact result must not scan additional directory pages');
  assert.equal(f.calls.post.length, 0, 'viewing a saved result cannot restart work');
});

test('linked workflow reads keep owner validation and do not show a foreign result', async (t) => {
  const f = fixture(t);
  f.state.read = async (_owner, id) => result(id, { owner_capsule_id: 'foreign-owner', status: 'accepted' });
  const panel = f.make({ initialWorkflowId: 'saved-result' });
  await panel.refresh();
  assert.match(panel.element.textContent, /did not match this agent/);
  assert.equal(walk(panel.element, node => node.attributes.get('aria-label') === 'Status: Reviewed').length, 0);
  assert.equal(f.calls.post.length, 0);
});

test('explicit selection reports the viewed workflow for returning to Process', async (t) => {
  const f = fixture(t), selections = [];
  const panel = f.make({ onSelectionChange: id => selections.push(id) });
  await panel.refresh();
  await view(panel, 'flow:2');
  assert.deepEqual(selections, ['flow:2']);
  panel.dispose();
  const reopened = f.make({ initialWorkflowId: selections[0] });
  await reopened.refresh();
  assert.equal(f.calls.read.at(-1).id, 'flow:2');
  assert.equal(f.calls.post.length, 0);
});

test('discarded manual plan explains that no agent response is needed and stops polling', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'cancelled' }),
    completion: { status: 'cancelled' }, delivery: { state: 'cancelled', reason: 'unused_manual_workflow' } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /Unused plan cancelled\. No agent response needed\./);
  assert.doesNotMatch(panel.element.textContent, /Agent response cancelled|Unused manual workflow/);
  assert.equal(f.timers.size, 0);
  assert.equal(f.calls.post.length, 0);
});

test('construction is idle; manual refresh is bounded and ready is runnable despite dispatch state', async (t) => {
  const f = fixture(t), panel = f.make();
  assert.deepEqual(f.calls, { list: [], read: [], post: [] }); assert.equal(f.timers.size, 0);
  f.state.page = { ...page(), incomplete: true, failedCount: 1, scannedCount: 3 };
  await panel.refresh();
  assert.equal(f.calls.list.length, 1);
  assert.equal(f.calls.list[0].owner, 'owner');
  assert.deepEqual(Object.keys(f.calls.list[0].options).sort(), ['cursor', 'limit', 'signal']);
  assert.equal(f.calls.list[0].options.limit, 16); assert.equal(f.calls.list[0].options.cursor, null);
  assert.ok(f.calls.list[0].options.signal instanceof AbortSignal);
  assert.equal(button(panel.element, 'Next page').hidden, true);
  assert.match(panel.element.textContent, /1 workflow records could not be read/);
  await view(panel);
  assert.equal(f.calls.read.length, 1); assert.equal(status(panel), 'Ready');
  assert.equal(button(panel.element, 'Run').disabled, false); assert.equal(f.timers.size, 0);
});

test('empty workflow pages show progress and require one explicit read per page', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.page = { ...page(), workflows: [], hasMore: true, nextCursor: 'cursor:1' };
  await panel.refresh();
  assert.match(panel.element.textContent, /Page 1 · 0 workflows/);
  assert.match(panel.element.textContent, /More pages are available/);
  assert.equal(f.calls.list.length, 1);
  f.state.page.nextCursor = 'cursor:2';
  button(panel.element, 'Next page').click(); await settle();
  assert.match(panel.element.textContent, /Page 2 · 0 workflows/);
  assert.equal(f.calls.list.length, 2);
  assert.equal(f.calls.list[1].options.cursor, 'cursor:1');
  f.state.page.hasMore = false;
  button(panel.element, 'Next page').click(); await settle();
  assert.match(panel.element.textContent, /Page 3 · 0 workflows/);
  assert.equal(f.calls.list.length, 3);
  assert.equal(button(panel.element, 'Next page').hidden, true);
  assert.doesNotMatch(panel.element.textContent, /More pages are available/);
  button(panel.element, 'First page').click(); await settle();
  assert.match(panel.element.textContent, /Page 1 · 0 workflows/);
  assert.equal(f.calls.list.at(-1).options.cursor, null);
  assert.equal(f.calls.post.length, 0);
  assert.equal(f.timers.size, 0);
});

test('workflow navigation blocks duplicate reads and retains its page after failure', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.page = { ...page(), hasMore: true, nextCursor: 'cursor:1' };
  await panel.refresh(); await view(panel);
  const held = f.hold(); f.state.list = () => held.promise;
  button(panel.element, 'Next page').click();
  button(panel.element, 'Next page').click(); await settle();
  assert.equal(f.calls.list.length, 2);
  assert.equal(button(panel.element, 'Next page').disabled, true);
  assert.equal(button(panel.element, 'First page').disabled, true);
  assert.equal(button(panel.element, 'View').disabled, true);
  assert.match(panel.element.textContent, /Loading workflows/);
  held.reject(new Error('Directory unavailable')); await settle();
  assert.match(panel.element.textContent, /Directory unavailable/);
  assert.match(panel.element.textContent, /Page 1 · 2 workflows/);
  assert.equal(button(panel.element, 'Next page').disabled, false);
  f.state.list = async () => ({ ...page(), workflows: [], hasMore: true, nextCursor: 'cursor:2' });
  button(panel.element, 'Next page').click(); await settle();
  assert.equal(f.calls.list.length, 3);
  assert.equal(f.calls.list.at(-1).options.cursor, 'cursor:1');
  assert.match(panel.element.textContent, /Page 2 · 0 workflows/);
  assert.match(panel.element.textContent, /flow:1 · viewed \(not on this page\)/);
  assert.equal(f.calls.read.length, 1);
  assert.equal(f.calls.post.length, 0);
});

test('saved qualification requires IDs and stays separate from new candidate allowance', async (t) => {
  const f = fixture(t), panel = f.make();
  await panel.refresh(); await view(panel);
  button(panel.element, 'Check permission').click(); await settle();
  field(panel.element, 'Candidate limit').value = '0';
  field(panel.element, 'Allow qualification of saved candidates').checked = true;
  button(panel.element, 'Allow builds').click(); await settle();
  assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /Enter the saved candidate IDs/);
  field(panel.element, 'Saved candidate IDs to review').value = 'saved-one';
  f.state.post = async () => {
    f.state.builds = { state: 'granted', max_candidates: 0, reserved_candidates: 0,
      review_candidate_ids: ['saved-one'], qualify_candidate_ids: ['saved-one'] };
    return { accepted: true };
  };
  button(panel.element, 'Allow builds').click(); await settle();
  assert.deepEqual(f.calls.post[0].body, { action: 'authorize_workflow_builds', workflow_id: 'flow:1',
    isolated_builds: { max_candidates: 0, review_candidate_ids: ['saved-one'], qualify_candidate_ids: ['saved-one'] } });
  assert.match(panel.element.textContent, /Saved checks: saved-one/);
});

test('manual build permission is explicit, bounded and refreshed after acknowledgement', async (t) => {
  const f = fixture(t), panel = f.make();
  await panel.refresh(); await view(panel);
  assert.equal(f.buildReads.length, 0);
  button(panel.element, 'Check permission').click(); await settle();
  assert.equal(f.buildReads.length, 1);
  assert.equal(button(panel.element, 'Allow builds').hidden, false);
  const limit = field(panel.element, 'Candidate limit');
  limit.value = '9'; button(panel.element, 'Allow builds').click(); await settle();
  assert.equal(f.calls.post.length, 0); assert.equal(limit.reported, true);
  limit.value = '2';
  const reviewIds = field(panel.element, 'Saved candidate IDs to review');
  reviewIds.value = 'saved-one\nsaved-two';
  f.state.post = async () => {
    f.state.builds = { state: 'granted', max_candidates: 2, reserved_candidates: 0, review_candidate_ids: ['saved-one', 'saved-two'] };
    return { accepted: true };
  };
  button(panel.element, 'Allow builds').click(); await settle();
  assert.deepEqual(f.calls.post[0].body, { action: 'authorize_workflow_builds', workflow_id: 'flow:1', isolated_builds: { max_candidates: 2, review_candidate_ids: ['saved-one', 'saved-two'] } });
  assert.match(panel.element.textContent, /Saved reviews: saved-one, saved-two/);
  assert.match(panel.element.textContent, /Builds allowed · 0 of 2 candidates reserved/);
  assert.equal(f.buildReads.length, 2);
  assert.equal(button(panel.element, 'Allow builds').hidden, true);
  button(panel.element, 'Allow builds').click(); await settle();
  assert.equal(f.calls.post.length, 1);
  await panel.refresh();
  assert.equal(f.buildReads.length, 2, 'ordinary refresh does not poll permissions');
});

test('late manual permission reads cannot cross a changed workflow selection', async (t) => {
  const f = fixture(t), panel = f.make();
  await panel.refresh(); await view(panel);
  const held = f.hold(); f.state.readBuilds = () => held.promise;
  button(panel.element, 'Check permission').click(); await settle();
  assert.equal(f.buildReads.length, 1);
  const picker = one(panel.element, n => n.attributes.get('aria-label') === 'Workflow to view');
  picker.value = 'flow:2'; button(panel.element, 'View').click();
  held.resolve({ state: 'granted', max_candidates: 8, reserved_candidates: 0 }); await settle();
  assert.equal(f.buildReads[0].options.signal.aborted, true);
  assert.doesNotMatch(panel.element.textContent, /Builds allowed/);
  assert.equal(button(panel.element, 'Allow builds').hidden, true);
  assert.equal(f.calls.post.length, 0);
});

test('child wait disables duplicate Run and review feedback drops the previous pass label', async (t) => {
  const f = fixture(t), panel = f.make();
  const response = result('flow:1', { status: 'waiting_children', has_run_request: true,
    rounds: [{ round_index: 0, operation_id: 'round', operation_status: 'active', supervisor_status: 'waiting_children' }] });
  f.state.read = async () => structuredClone(response);
  await panel.refresh(); await view(panel);
  assert.equal(button(panel.element, 'Run').disabled, true);
  button(panel.element, 'Run').click(); assert.equal(f.calls.post.length, 0);
  assert.match(panel.element.textContent, /Parent resources: clear/);
  assert.match(panel.element.textContent, /Child resources are tracked separately/);
  response.workflow.status = 'reviewing'; response.dispatch.active = true;
  await f.tick(5000);
  assert.match(panel.element.textContent, /Checking the saved work and review evidence/);
  assert.doesNotMatch(panel.element.textContent, /Waiting for team/);
  assert.equal(button(panel.element, 'Run').disabled, true);
});

test('queued work polls only its selection and completion stops polling without losing disclosures or drafts', async (t) => {
  const f = fixture(t), panel = f.make();
  let response = result('flow:1', { has_run_request: true, outputs: { wa: {}, review: {} } });
  f.state.read = async () => structuredClone(response);
  const rows = draft(panel), originalInput = field(rows[0], 'Assignment');
  await panel.refresh(); await view(panel);
  assert.equal(status(panel), 'Queued'); assert.equal(button(panel.element, 'Run').disabled, true);
  assert.equal(button(panel.element, 'Pause').disabled, false);
  assert.equal(f.timers.size, 1); assert.match(panel.element.textContent, /2 output references/);
  assert.equal(walk(panel.element, (node) => node.tagName === 'SUMMARY' && node.textContent === 'Task list').length, 0);
  disclosure(panel.element, 'Rounds and reviews').open = true;
  await f.tick(4999); assert.equal(f.calls.read.length, 1);
  response.workflow.policy.task_list_requested = true;
  response.workflow.task_list = [{ workload_id: 'wa', role: 'worker', status: 'pending', prompt: 'Task text', depends_on: [] }];
  await f.tick(1);
  assert.equal(f.calls.read.length, 2); assert.equal(f.calls.list.length, 1);
  assert.equal(disclosure(panel.element, 'Rounds and reviews').open, true);
  assert.match(disclosure(panel.element, 'Task list').textContent, /Task text/);
  assert.equal(field(assignments(panel)[0], 'Assignment'), originalInput); assert.equal(originalInput.value, 'Build the artifact.');
  response.workflow.status = 'accepted';
  response.completion = { schema_version: 1, workflow_id: 'flow:1', owner_capsule_id: 'owner', status: 'accepted', reason: 'Reviewed', current_operation_id: null, round_count: 0 };
  await f.tick(5000); assert.equal(status(panel), 'Reviewed'); assert.equal(f.timers.size, 0);
  await f.tick(30000); assert.equal(f.calls.read.length, 3); assert.equal(f.calls.list.length, 1);
});

test('resource truth and identity checks prevent misleading status and foreign projections', async (t) => {
  const f = fixture(t), panel = f.make();
  let response = result('flow:1', { status: 'pausing', desired_control: 'paused', resource_status: 'active', has_run_request: true });
  f.state.read = async () => structuredClone(response);
  await panel.refresh(); await view(panel); assert.equal(status(panel), 'Pausing');
  response.workflow.status = 'stopping'; response.workflow.desired_control = 'cancelled';
  await panel.refresh(); assert.equal(status(panel), 'Stopping');
  response.workflow.resource_status = 'cleanup_required';
  await panel.refresh(); assert.equal(status(panel), 'Cleanup needed');
  response = result('flow:1', { owner_capsule_id: 'foreign', reason: 'FOREIGN CONTENT' });
  await panel.refresh(); assert.equal(status(panel), 'Cleanup needed');
  assert.match(panel.element.textContent, /did not match this agent or schema/); assert.doesNotMatch(panel.element.textContent, /FOREIGN CONTENT/);
  response = result('flow:2', { reason: 'WRONG WORKFLOW' });
  await panel.refresh(); assert.equal(status(panel), 'Cleanup needed'); assert.doesNotMatch(panel.element.textContent, /WRONG WORKFLOW/);
});

test('reads serialize across refresh and polling; stale selections and lifecycle completions are ignored', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async (owner, id) => result(id, { has_run_request: true });
  await panel.refresh(); await view(panel);
  const held = f.hold(); let active = 0, maximum = 0;
  f.state.read = async (owner, id) => { active++; maximum = Math.max(maximum, active); try { return await held.promise; } finally { active--; } };
  await f.tick(5000); assert.equal(active, 1);
  const refreshA = panel.refresh(), refreshB = panel.refresh(); await settle();
  assert.equal(active, 1); assert.equal(f.calls.read.at(-1).options.signal.aborted, true);
  await view(panel, 'flow:2');
  f.state.read = async (owner, id) => result(id, { reason: 'CURRENT SELECTION', has_run_request: true });
  held.resolve(result('flow:1', { reason: 'STALE SELECTION' }));
  await Promise.all([refreshA, refreshB]); await settle();
  assert.equal(maximum, 1); assert.equal(f.calls.read.at(-1).id, 'flow:2');
  assert.match(panel.element.textContent, /CURRENT SELECTION/); assert.doesNotMatch(panel.element.textContent, /STALE SELECTION/);
  const late = f.hold(); f.state.read = () => late.promise;
  const pendingRefresh = panel.refresh(); await settle();
  panel.suspend(); assert.equal(f.calls.read.at(-1).options.signal.aborted, true); assert.equal(f.timers.size, 0);
  const count = f.calls.read.length; await f.tick(10000); assert.equal(f.calls.read.length, count);
  late.resolve(result('flow:2', { reason: 'AFTER SUSPEND' })); await pendingRefresh;
  assert.doesNotMatch(panel.element.textContent, /AFTER SUSPEND/);
  f.state.read = async (owner, id) => result(id, { has_run_request: true });
  panel.resume(); await settle(); assert.equal(f.timers.size, 1);
  f.document.visibilityState = 'hidden'; f.document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(f.timers.size, 0); const hiddenReads = f.calls.read.length;
  await panel.refresh(); await f.tick(10000); assert.equal(f.calls.read.length, hiddenReads);
  f.document.visibilityState = 'visible'; f.document.dispatchEvent(new Event('visibilitychange')); await settle();
  const disposedRead = f.hold(); f.state.read = () => disposedRead.promise;
  const finalRefresh = panel.refresh(); await settle(); panel.dispose();
  assert.equal(f.calls.read.at(-1).options.signal.aborted, true);
  disposedRead.resolve(result('flow:2', { reason: 'AFTER DISPOSE' })); await finalRefresh;
  assert.doesNotMatch(panel.element.textContent, /AFTER DISPOSE/);
  assert.equal(f.timers.size, 0); assert.equal(f.document.listeners.get('visibilitychange').size, 0);
});

test('unknown POST outcome remains pending through GET, set-aside and explicit byte-identical retry', async (t) => {
  const f = fixture(t), panel = f.make(); await panel.refresh(); await view(panel);
  const held = f.hold(); f.state.post = () => held.promise;
  button(panel.element, 'Run').click(); await settle();
  button(panel.element, 'Run').dispatchEvent(new Event('click'));
  button(panel.element, 'Retry request').dispatchEvent(new Event('click'));
  assert.equal(f.calls.post.length, 1);
  const original = f.calls.post[0];
  assert.equal(original.body.action, 'run_workflow'); assert.ok(original.body.run_id);
  held.reject(new Error('Request timed out; outcome unknown')); await settle();
  assert.match(panel.element.textContent, /Request timed out/);
  await panel.refresh(); assert.equal(button(panel.element, 'Retry request').hidden, false);
  assert.equal(button(panel.element, 'Run').disabled, true); assert.equal(f.calls.post.length, 1);
  button(panel.element, 'Set aside request').click(); await settle();
  const history = disclosure(panel.element, 'Unconfirmed requests');
  assert.equal(history.hidden, false); assert.match(history.textContent, /flow:1.*run_workflow/);
  assert.match(panel.element.textContent, /Nothing was cancelled or retried/);
  button(history, 'Resolve request').click(); await settle(); assert.equal(f.calls.post.length, 1);
  const matching = f.hold(); f.state.read = () => matching.promise; f.state.post = async () => ({});
  button(panel.element, 'Retry request').click(); await settle();
  assert.equal(f.calls.post.length, 2); assert.equal(f.calls.post[1].bytes, original.bytes);
  assert.deepEqual(f.calls.post[1].body, original.body);
  assert.equal(button(panel.element, 'Run').disabled, true);
  matching.resolve(result()); await settle();
  assert.equal(button(panel.element, 'Retry request').hidden, true);
  assert.equal(button(panel.element, 'Run').disabled, false);
  assert.ok(f.calls.post.every((call) => call.body.action === 'run_workflow'));
});

test('suspending a POST aborts it; resume performs reads only and a late acknowledgement cannot unlock intent', async (t) => {
  const f = fixture(t), panel = f.make(); await panel.refresh(); await view(panel);
  const held = f.hold(); f.state.post = () => held.promise;
  button(panel.element, 'Run').click(); await settle();
  panel.suspend(); assert.equal(f.calls.post[0].options.signal.aborted, true); assert.equal(f.timers.size, 0);
  const reads = f.calls.read.length; panel.resume(); await settle();
  assert.ok(f.calls.read.length > reads); assert.equal(f.calls.post.length, 1);
  held.resolve({ accepted: true }); await settle();
  assert.equal(button(panel.element, 'Retry request').hidden, false);
  assert.equal(button(panel.element, 'Run').disabled, true);
  assert.doesNotMatch(panel.element.textContent, /Request confirmed; status refreshed/);
  await panel.refresh(); assert.equal(f.calls.post.length, 1);
  assert.equal(button(panel.element, 'Retry request').hidden, false);
});

test('save sends edited assignments and policy exactly, validates hidden numbers, and waits for acknowledgement plus matching read', async (t) => {
  const f = fixture(t), panel = f.make(), rows = draft(panel);
  const policy = disclosure(panel.element, 'Policy'); assert.equal(policy.open, false);
  assert.equal(field(policy, 'Show task list').checked, false);
  assert.equal(field(policy, 'Return results to agent').checked, true);
  field(policy, 'Parallel workers').value = '0'; submit(panel); await settle();
  assert.equal(f.calls.post.length, 0); assert.equal(policy.open, true);
  assert.match(panel.element.textContent, /Check Policy:.*whole numbers/);
  assert.equal(f.document.activeElement, field(policy, 'Parallel workers'));
  assert.equal(field(policy, 'Parallel workers').reported, true);
  field(disclosure(panel.element, 'New workflow'), 'Workflow ID').value = 'saved:edited';
  field(rows[0], 'Task ID').value = 'build'; field(rows[0], 'Output limit').value = '1234';
  field(rows[1], 'Task ID').value = 'review'; field(rows[1], 'Dependencies').value = ' build ';
  const phases = rows.map((row) => { const control = field(row, 'Phase'); assert.ok(control.options.length); control.value = control.options.at(-1).value; return control.value; });
  field(policy, 'Repair rounds').value = '4'; field(policy, 'Parallel workers').value = '8';
  field(policy, 'Time limit (seconds)').value = '3600'; field(policy, 'Show task list').checked = true;
  const post = f.hold(), read = f.hold(); f.state.post = () => post.promise; f.state.read = () => read.promise;
  submit(panel); await settle(); assert.equal(f.calls.post.length, 1);
  assert.deepEqual(f.calls.post[0].body, { action: 'create_workflow', workflow_id: 'saved:edited', owner_capsule_id: 'owner',
    workloads: [
      { workload_id: 'build', capsule_id: 'worker', role: 'worker', routing_phase: phases[0], prompt: 'Build the artifact.', depends_on: [], max_output_tokens: 1234 },
      { workload_id: 'review', capsule_id: 'reviewer', role: 'reviewer', routing_phase: phases[1], prompt: 'Review the artifact.', depends_on: ['build'], max_output_tokens: 4096 }
    ], policy: { max_repair_rounds: 4, max_workers: 8, deadline_seconds: 3600, task_list_requested: true }, notify_owner: true, command_id: 'command:2' });
  const fieldset = one(panel.element, (node) => node.tagName === 'FIELDSET' && node.parentElement.tagName === 'FORM'); assert.equal(fieldset.disabled, true);
  post.resolve({}); await settle(); assert.equal(fieldset.disabled, true);
  read.resolve(result('wrong')); await settle(); assert.equal(fieldset.disabled, true);
  f.state.read = async () => result('saved:edited'); await panel.refresh(); assert.equal(fieldset.disabled, false);
  assert.equal(f.calls.post.length, 1);
  const defaults = f.make(); draft(defaults); f.state.read = async (owner, id) => result(id);
  f.state.post = async () => ({}); submit(defaults); await settle();
  assert.equal(f.calls.post.length, 2);
  // Source305: the cap is blank by default, so it is left out and repairs go on while they make progress.
  // Source307a: the time limit is blank (Auto) by default too, so the catch-all decides it.
  assert.deepEqual(f.calls.post[1].body.policy, { max_workers: 4, task_list_requested: false });
});

test('background reads preserve the focused unviewed picker choice until explicit View', async (t) => {
  const f = fixture(t);
  f.state.read = async (owner, id) => result(id, { has_run_request: true });
  const panel = f.make();
  f.document.append(panel.element);
  await panel.refresh();
  await view(panel, 'flow:1');
  assert.equal(status(panel), 'Queued');
  assert.equal(f.calls.list.length, 1);
  assert.deepEqual(f.calls.read.map(({ owner, id }) => [owner, id]), [['owner', 'flow:1']]);
  const picker = one(panel.element, (node) => node.tagName === 'SELECT' && node.attributes.get('aria-label') === 'Workflow to view');
  const firstOption = picker.options[0], secondOption = picker.options[1];
  picker.value = 'flow:2';
  picker.dispatchEvent(new Event('change'));
  picker.focus();
  await f.tick(5000);
  assert.strictEqual(one(panel.element, (node) => node.attributes.get('aria-label') === 'Workflow to view'), picker);
  assert.equal(picker.value, 'flow:2');
  assert.strictEqual(f.document.activeElement, picker);
  assert.strictEqual(picker.options[0], firstOption);
  assert.strictEqual(picker.options[1], secondOption);
  assert.equal(f.calls.list.length, 1);
  assert.deepEqual(f.calls.read.map(({ owner, id }) => [owner, id]), [['owner', 'flow:1'], ['owner', 'flow:1']]);
  await panel.refresh();
  assert.strictEqual(one(panel.element, (node) => node.attributes.get('aria-label') === 'Workflow to view'), picker);
  assert.equal(picker.value, 'flow:2');
  assert.strictEqual(f.document.activeElement, picker);
  assert.strictEqual(picker.options[0], firstOption);
  assert.strictEqual(picker.options[1], secondOption);
  assert.equal(f.calls.list.length, 2);
  assert.deepEqual(f.calls.read.map(({ owner, id }) => [owner, id]), [['owner', 'flow:1'], ['owner', 'flow:1'], ['owner', 'flow:1']]);
  button(panel.element, 'View').click();
  await settle();
  assert.strictEqual(one(panel.element, (node) => node.attributes.get('aria-label') === 'Workflow to view'), picker);
  assert.equal(picker.value, 'flow:2');
  assert.equal(f.calls.list.length, 2);
  assert.deepEqual(f.calls.read.map(({ owner, id }) => [owner, id]), [['owner', 'flow:1'], ['owner', 'flow:1'], ['owner', 'flow:1'], ['owner', 'flow:2']]);
  assert.equal(f.calls.post.length, 0);
});

test('context refresh preserves draft nodes and selection; missing methods render unavailable without work', async (t) => {
  const f = fixture(t), panel = f.make(), rows = draft(panel);
  const agent = field(rows[0], 'Agent'), assignment = field(rows[0], 'Assignment'), options = disclosure(rows[0], 'Options');
  options.open = true; field(rows[0], 'Task ID').value = 'draft-id';
  const graph = structuredClone(f.graph); graph.capsules.push(capsule('new-worker'));
  panel.updateContext(f.projection, graph);
  const current = assignments(panel); assert.equal(current[0], rows[0]);
  assert.equal(field(current[0], 'Agent'), agent); assert.equal(agent.value, 'worker');
  assert.deepEqual(agent.options.map((option) => option.value), ['worker', 'new-worker']);
  assert.equal(field(current[0], 'Assignment'), assignment); assert.equal(assignment.value, 'Build the artifact.');
  assert.equal(disclosure(current[0], 'Options'), options); assert.equal(options.open, true);
  assert.equal(field(current[0], 'Task ID').value, 'draft-id');
  assert.throws(() => panel.updateContext({ capsule: capsule('foreign') }, graph), /cannot change to another owner/);
  assert.equal(agent.value, 'worker'); assert.equal(assignment.value, 'Build the artifact.');
  panel.dispose();
  const unavailable = f.make({ orchestratorClient: {} });
  assert.match(unavailable.element.textContent, /Workflows are unavailable in this client/);
  await unavailable.refresh(); unavailable.resume(); unavailable.suspend();
  assert.deepEqual(f.calls, { list: [], read: [], post: [] }); assert.equal(f.timers.size, 0);
  assert.equal(f.document.listeners.get('visibilitychange')?.size ?? 0, 0);
});


test('task timeout identifies the stopped assignment without offering terminal replay', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', {
    status: 'blocked', reason: 'workload_task_timeout:review',
    rounds: [{ round_index: 0, operation_id: 'op:1', operation_status: 'failed' }]
  }), completion: { status: 'blocked' } });
  await panel.refresh(); await view(panel);
  assert.equal(status(panel), 'Needs attention');
  assert.match(panel.element.textContent, /Task review reached its time limit/);
  assert.match(panel.element.textContent, /Inspect its saved activity and results before starting new work/);
  assert.doesNotMatch(panel.element.textContent, /missing_or_mismatched_output|workload_task_timeout/);
  assert.equal(button(panel.element, 'Run').hidden, true);
  assert.equal(button(panel.element, 'Resume').hidden, true);
  assert.equal(f.calls.post.length, 0);
});


test('inbox start validates IDs, sends one exact trigger and keeps cancellation visible', async (t) => {
  const f = fixture(t), panel = f.make(), gate = deferred();
  const trigger = {message_id: 'worker/done', sender_capsule_id: 'worker/one'};
  let sent = false;
  f.state.read = async () => result('flow:1', sent ? {has_run_request: true, wait_for_message: trigger, message_received: false} : {});
  f.state.post = async () => {await gate.promise; sent = true; return {};};
  await panel.refresh(); await view(panel);
  const timing = one(panel.element, (node) => node.attributes.get('aria-label') === 'Start');
  timing.value = 'message'; timing.dispatchEvent(new Event('change'));
  button(panel.element, 'Wait for message').click();
  assert.equal(f.calls.post.length, 0);
  field(panel.element, 'Message ID').value = trigger.message_id;
  field(panel.element, 'Sender agent ID').value = trigger.sender_capsule_id;
  button(panel.element, 'Wait for message').click(); button(panel.element, 'Wait for message').click();
  await settle();
  assert.equal(f.calls.post.length, 1);
  assert.deepEqual(f.calls.post[0].body.wait_for_message, trigger);
  gate.resolve(); await settle();
  assert.equal(status(panel), 'Waiting for message');
  assert.equal(button(panel.element, 'Pause').disabled, false);
  assert.equal(button(panel.element, 'Cancel').disabled, false);
  assert.match(panel.element.textContent, /Saved tasks and limits remain unchanged/);
});


test('recent workflow reordering retains keyboard focus but never takes it from another field', async t => {
  const f = fixture(t), panel = f.make();
  await panel.refresh(); await view(panel, 'flow:1'); await view(panel, 'flow:2');
  const recent = button(panel.element, 'flow:1'); recent.focus(); recent.click(); await settle();
  assert.equal(button(panel.element, 'flow:1'), recent, 'same button survives moving to the front');
  assert.equal(document.activeElement, recent);
  const hold = f.hold(); f.state.read = () => hold.promise;
  button(panel.element, 'flow:2').click();
  const draft = one(panel.element, n => n.attributes.get('aria-label') === 'Workflow ID' && n.parentNode.className.includes('process-run-picker'));
  draft.value = 'typing-next'; draft.focus();
  hold.resolve(result('flow:2')); await settle();
  assert.equal(document.activeElement, draft);
  assert.equal(draft.value, 'typing-next');
  assert.equal(f.calls.post.length, 0);
});


test('owner workflow state retains incomplete drafts and navigation, but rereads permission on remount', async t => {
  const f = fixture(t), panel = f.make({ initialWorkflowId: 'flow:1' });
  await panel.refresh(); await view(panel, 'flow:2');
  const rows = draft(panel);
  field(rows[0], 'Assignment').value = 'Unfinished instructions\n  keep whitespace';
  field(rows[0], 'Output limit').value = '0';
  disclosure(rows[0], 'Options').open = true;
  disclosure(panel.element, 'New workflow').open = true;
  disclosure(panel.element, 'Policy').open = true;
  field(panel.element, 'Parallel workers').value = '99';
  field(panel.element, 'Return results to agent').checked = false;
  field(panel.element, 'Start').value = 'message';
  field(panel.element, 'Message ID').value = 'draft:message';
  field(panel.element, 'Candidate limit').value = '3';
  field(panel.element, 'Saved candidate IDs to review').value = 'candidate:one';
  disclosure(panel.element, 'Rounds and reviews').open = true;
  panel.dispose();
  const saved = JSON.parse(JSON.stringify(panel.exportState()));
  assert.equal(saved.selected, 'flow:2');
  assert.equal('buildPermissionState' in saved, false);
  const graph = { capsules: f.graph.capsules.filter(c => c.capsule_id !== 'worker') };
  const restored = f.make({ initialViewState: saved, graph });
  assert.equal(field(assignments(restored)[0], 'Assignment').value, 'Unfinished instructions\n  keep whitespace');
  assert.equal(field(assignments(restored)[0], 'Output limit').value, '0');
  assert.equal(field(assignments(restored)[0], 'Agent').value, 'worker');
  assert.equal(field(assignments(restored)[0], 'Agent').options.find(o => o.value === 'worker').disabled, true);
  assert.equal(disclosure(assignments(restored)[0], 'Options').open, true);
  assert.equal(disclosure(restored.element, 'New workflow').open, true);
  assert.equal(disclosure(restored.element, 'Policy').open, true);
  assert.equal(field(restored.element, 'Parallel workers').value, '99');
  assert.equal(field(restored.element, 'Return results to agent').checked, false);
  assert.equal(button(restored.element, 'Allow builds').hidden, true);
  await restored.refresh();
  assert.equal(f.calls.read.at(-1).id, 'flow:2');
  assert.equal(field(restored.element, 'Message ID').value, 'draft:message');
  assert.equal(disclosure(restored.element, 'Rounds and reviews').open, true);
  assert.ok(button(restored.element, 'flow:1'));
  assert.equal(f.calls.post.length, 0);
  const foreign = f.make({ initialViewState: { ...saved, owner: 'other' } });
  assert.equal(field(foreign.element, 'Parallel workers').value, '4', 'owner drafts cannot cross');
});

test('remount retains an interrupted workflow request byte for byte without automatic retry', async t => {
  const f = fixture(t), gate = f.hold(), panel = f.make();
  f.state.post = () => gate.promise;
  for (const row of draft(panel)) field(row, 'Phase').value = field(row, 'Phase').options.at(-1).value;
  submit(panel); await settle();
  assert.equal(f.calls.post.length, 1);
  panel.dispose();
  const saved = JSON.parse(JSON.stringify(panel.exportState()));
  assert.equal(saved.pending.acknowledged, false);
  assert.match(saved.pending.error, /not confirmed/);
  const restored = f.make({ initialViewState: saved });
  await restored.refresh(); await f.tick(30_000);
  assert.equal(f.calls.post.length, 1, 'mount, status read and idle time cannot resend');
  assert.equal(button(restored.element, 'Retry request').hidden, false);
  f.state.post = async () => ({});
  button(restored.element, 'Retry request').click(); await settle();
  assert.equal(f.calls.post.length, 2);
  assert.equal(f.calls.post[1].bytes, f.calls.post[0].bytes);
  gate.resolve({}); await settle();
  assert.equal(f.calls.post.length, 2);
});


test('global workflow chooser uses current owner reads and delegates cross-owner navigation only when no request is pending', async t => {
  const f = fixture(t), navigations = [], reads = [], writes = [], gate = f.hold();
  const panel = f.make({ onOpenWorkflow: (owner, id) => navigations.push([owner, id]),
    orchestratorClient: {
      listWorkflows: async () => page(),
      readWorkflow: async (owner, id) => { reads.push([owner, id]); return result(id); },
      listWorkflowDirectory: async () => ({ available: true, workflows: [
        { workflow_id: 'flow:1', owner_capsule_id: 'owner', can_open: true, created_at_ms: 1 },
        { workflow_id: 'flow:other', owner_capsule_id: 'other', can_open: true, created_at_ms: 1 }
      ], hasMore: false, nextCursor: null })
    }, governanceClient: { manageOrchestrator: body => { writes.push(body); return gate.promise; } }
  });
  const chooser = disclosure(panel.element, 'Find work across agents');
  chooser.open = true; chooser.dispatchEvent(new Event('toggle')); await settle();
  const opens = buttons(chooser, 'Open workflow');
  opens[0].click(); await settle();
  assert.deepEqual(reads, [['owner', 'flow:1']]); assert.deepEqual(navigations, []);
  opens[1].click(); await settle();
  assert.deepEqual(navigations, [['other', 'flow:other']]);
  button(panel.element, 'Run').click(); await settle();
  assert.equal(writes.length, 1);
  opens[1].click(); await settle();
  assert.equal(navigations.length, 1);
  assert.match(chooser.textContent, /Finish the current workflow request/);
  const saved = panel.exportState();
  assert.equal(saved.globalDirectory.open, true);
  panel.dispose(); gate.resolve({}); await settle();
});

test('a host-interrupted reply keeps completed work and never offers automatic rerun', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'accepted' }),
    completion: { status: 'accepted' }, delivery: { state: 'indeterminate', reason: 'host_interrupted' } });
  await panel.refresh(); await view(panel);
  assert.match(panel.element.textContent, /Rocko stopped while reporting the team result/);
  assert.match(panel.element.textContent, /interrupted reply was not retried/);
  assert.doesNotMatch(panel.element.textContent, /Agent response cancelled/);
  assert.equal(f.timers.size, 0);
  assert.equal(f.calls.post.length, 0);
  assert.equal(button(panel.element, 'Run').disabled, true);
  panel.dispose();
});

for (const busy of [false, true]) test(`projected cleanup_required permits only inactive cleanup verification (busy=${busy})`, async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async () => ({ ...result('flow:1', { status: 'cleanup_required', resource_status: 'cleanup_required', has_run_request: true }),
    dispatch: { state: 'cleanup_required', active: busy, recovery_required: true } });
  await panel.refresh(); await view(panel);
  const recover = button(panel.element, 'Verify cleanup');
  assert.equal(recover.disabled, busy);
  recover.click();
  assert.deepEqual(f.calls.post.map(call => call.body), busy ? [] : [{ action: 'recover_workflow', workflow_id: 'flow:1' }]);
  await settle();
});

test('a workflow shows its own time limit and says when a running job moved it (Source318a)', async (t) => {
  const f = fixture(t), panel = f.make();
  const ends = 1794370607611186419, when = new Date(ends / 1e6).toLocaleString();
  const shown = async (changes) => {
    f.state.read = async () => result('flow:1', { has_run_request: true, ...changes });
    await panel.refresh(); await view(panel);
    return panel.element.textContent;
  };
  // Running, with a limit the lead sent, moved once by a job that was still getting somewhere.
  let text = await shown({ status: 'active', catch_all: { basis: 'set', seconds: 3900, ends_at_ns: ends },
    limit_moves: { count: 1, seconds: 3600 } });
  assert.ok(text.includes(`This workflow's time limit ends ${when}. A job that was still getting somewhere moved it 1 time (60 minutes in all), so the work was not cut.`), text);
  // Running, no limit sent, never moved: the end, and that it grows.
  text = await shown({ status: 'active', catch_all: { basis: 'start', seconds: 1800, ends_at_ns: ends } });
  assert.ok(text.includes(`This workflow's time limit ends ${when} and grows as rounds are added.`), text);
  assert.doesNotMatch(text, /moved it/);
  // Finished: only a move is said, and no end.
  text = await shown({ status: 'accepted', reason: 'reviews_accepted', catch_all: { basis: 'set', seconds: 7500, ends_at_ns: ends },
    limit_moves: { count: 2, seconds: 7200 } });
  assert.ok(text.includes(`This workflow's time limit: A job that was still getting somewhere moved it 2 times (120 minutes in all), so the work was not cut.`), text);
  assert.doesNotMatch(text, /time limit ends/);
  // Finished and never moved, or a read with no limit in it: nothing is added.
  text = await shown({ status: 'accepted', reason: 'reviews_accepted', catch_all: { basis: 'set', seconds: 300, ends_at_ns: ends } });
  assert.doesNotMatch(text, /This workflow's time limit/);
  text = await shown({ status: 'active' });
  assert.doesNotMatch(text, /This workflow's time limit/);
  text = await shown({ status: 'active', catch_all: { basis: 'set', seconds: 300, ends_at_ns: null }, limit_moves: { count: 0, seconds: 0 } });
  assert.doesNotMatch(text, /This workflow's time limit/);
  assert.equal(f.calls.post.length, 0);
});

test('a finished workflow shows each stopped job in AR\'s own words, or that its job report is not available (Source323a)', async (t) => {
  const f = fixture(t), panel = f.make();
  const shown = async (changes) => {
    f.state.read = async () => result('flow:1', { has_run_request: true, ...changes });
    await panel.refresh(); await view(panel);
    return panel.element.textContent;
  };
  const stop = 'The worker job on grok for step edit stopped: the person pressed Stop. Kept: its changes so far are kept as a patch (2 files changed).';
  const noEnd = 'One own-tools job of this workflow had not recorded its end when this was written. What it kept is in that job\'s own record, not in this list. Step: edit.';
  const missing = 'AR\'s job report for this workflow is not available: AR could not save or read it. Whether a job of it was stopped, and what was kept, is in each job\'s own record, not here.';
  // TRIAL23C and 23D: before, the page said "Cancelled by you." and nothing of the job.
  let text = await shown({ status: 'cancelled', reason: 'user_cancelled',
    job_report: { schema_version: 1, stop_count: 1, stops: [{ line: stop }], no_end: { count: 1, line: noEnd } } });
  assert.ok(text.includes('Cancelled by you.') && text.includes(stop) && text.includes(noEnd), text);
  text = await shown({ status: 'blocked', reason: 'workflow_deadline', job_report: { schema_version: 1, unavailable: { line: missing } } });
  assert.ok(text.includes(missing), text);
  // Nothing to say: nothing is added. A moved limit alone is not a stop (its own line is the one above).
  text = await shown({ status: 'accepted', reason: 'reviews_accepted' });
  assert.doesNotMatch(text, /stopped:|job report/);
  text = await shown({ status: 'accepted', reason: 'reviews_accepted', limit_moves: { count: 1, seconds: 3600 },
    job_report: { schema_version: 1, stop_count: 0, stops: [], limit: { moves: 1, line: 'A running job moved this workflow\'s time limit 1 time.' } } });
  assert.doesNotMatch(text, /stopped:|job report|moved this workflow/);
  assert.equal(f.calls.post.length, 0);
});

test('poll1: the 5 s timer reads the selected workflow with the poll marker; a View click reads it without', async (t) => {
  const f = fixture(t), panel = f.make();
  f.state.read = async (_owner, id) => ({ ...result(id, { status: 'active', has_run_request: true }),
    dispatch: { state: 'running', active: true } });
  await panel.refresh(); await view(panel);
  const clicked = f.calls.read.length;
  assert.ok(clicked >= 1 && f.calls.read.every((call) => call.options.poll !== true), 'the click reads unmarked');
  await f.tick(5000);
  assert.equal(f.calls.read.length, clicked + 1);
  assert.equal(f.calls.read.at(-1).options.poll, true, 'the timer reads marked');
});
