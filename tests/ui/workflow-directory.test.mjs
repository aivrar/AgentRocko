import test from 'node:test';
import assert from 'node:assert/strict';
import { OrchestratorClient } from '../../src/agent_rocko/ui/orchestrator-client.js';
import { createWorkflowDirectoryPanel } from '../../src/agent_rocko/ui/workflow-directory-panel.js';

const wire = (rows = []) => ({ schema_version: 1, mode: 'newest', available: true, workflows: rows,
  next_cursor: null, has_more: false, scanned_count: rows.length, failed_count: 0, incomplete: false });
const row = (id = 'work', owner = 'rocko') => ({ workflow_id: id, owner_capsule_id: owner,
  created_at_ms: 2000000000000, terminal_status: null, activity: null, can_open: true });

test('global client accepts permission-separated rows and rejects crossed modes, cursors and activity', async () => {
  const calls = [];
  let response = wire([row('public', 'owner-a'), { ...row('summary', 'owner-b'), can_open: false }]);
  const client = new OrchestratorClient({ async invoke(path, options) { calls.push({ path, options }); return structuredClone(response); } });
  const controller = new AbortController();
  const page = await client.listWorkflowDirectory({ signal: controller.signal });
  assert.equal(page.workflows.length, 2); assert.equal(page.workflows[1].can_open, false);
  assert.equal(calls[0].options.signal, controller.signal);
  assert.equal(new URL(calls[0].path, 'http://local').searchParams.get('action'), 'workflow_directory');
  for (const change of [
    value => { value.mode = 'active'; },
    value => { value.next_cursor = 'a1:wrong-mode'; value.has_more = true; },
    value => { value.workflows[0].activity = 'working'; },
    value => { value.available = false; },
    value => { value.workflows.push(value.workflows[0]); value.scanned_count++; },
    value => { value.workflows[0].can_open = 'yes'; },
  ]) {
    response = wire([row()]); change(response);
    await assert.rejects(client.listWorkflowDirectory());
  }
  response = { ...wire(), mode: 'active', available: false };
  assert.equal((await client.listWorkflowDirectory({ mode: 'active' })).available, false);
  const count = calls.length;
  await assert.rejects(client.listWorkflowDirectory({ mode: 'newest', cursor: 'a1:wrong' }));
  assert.equal(calls.length, count);
});

class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.listeners = {}; this.value = ''; this._text = ''; this.open = false; this.disabled = false; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; this._text = ''; }
  set textContent(value) { this.children = []; this._text = value; }
  get textContent() { return this._text + this.children.map(item => item.textContent).join(''); }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, action) { this.listeners[name] = action; }
  fire(name) { if (!this.disabled) return this.listeners[name]?.({ target: this }); }
}
const walk = node => [node, ...node.children.flatMap(walk)];
const control = (panel, name) => {
  const result = walk(panel.element).find(item => item.attrs['aria-label'] === name || item.tagName === 'BUTTON' && item.textContent === name);
  assert.ok(result, `Missing ${name}`); return result;
};
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
function fixture(t) {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag), visibilityState: 'visible' };
  t.after(() => { globalThis.document = previous; });
  let response = { mode: 'newest', available: true, workflows: [row('first', 'another-owner')],
    nextCursor: 'n1:2000000000000000000:operation/one', hasMore: true, scannedCount: 1, failedCount: 0, incomplete: false };
  let failure = null, allowOpen = true;
  const calls = [], opened = [];
  const make = () => createWorkflowDirectoryPanel({ orchestratorClient: {
    async listWorkflowDirectory(args) { calls.push(args); if (failure) throw failure; return structuredClone(response); }
  }, onOpen: item => { opened.push(item); }, canOpen: () => allowOpen });
  const panel = make(); t.after(() => panel.dispose());
  return { panel, calls, opened, make, setResponse: value => { response = value; },
    fail: value => { failure = value; }, allow: value => { allowOpen = value; } };
}

test('chooser is lazy, keeps failed page/filter, and delegates opening without touching its owner', async t => {
  const f = fixture(t);
  assert.equal(f.calls.length, 0);
  f.panel.element.open = true; f.panel.element.fire('toggle'); await settle();
  assert.equal(f.calls.length, 1);
  const filter = control(f.panel, 'Filter this work page'); filter.value = 'first'; filter.fire('input');
  f.fail(new Error('Disconnected')); control(f.panel, 'Next work page').fire('click'); await settle();
  assert.equal(filter.value, 'first'); assert.match(f.panel.element.textContent, /Previous page retained/);
  assert.equal(f.panel.exportState().pageNumber, 1);
  f.allow(false); control(f.panel, 'Open workflow').fire('click'); await settle();
  assert.equal(f.opened.length, 0); assert.match(f.panel.element.textContent, /Finish the current workflow request/);
  f.allow(true); control(f.panel, 'Open workflow').fire('click'); await settle();
  assert.deepEqual(f.opened, [{ ownerCapsuleId: 'another-owner', workflowId: 'first' }]);
  assert.equal(f.panel.exportState().filter, 'first');
});

test('active unavailable is explicit and restored state revalidates without retaining trusted rows', async t => {
  const f = fixture(t);
  f.setResponse({ mode: 'active', available: false, workflows: [], nextCursor: null, hasMore: false,
    scannedCount: 0, failedCount: 0, incomplete: false });
  const mode = control(f.panel, 'Work directory'); mode.value = 'active'; mode.fire('change'); await settle();
  assert.match(f.panel.element.textContent, /does not mean that no work is pending/);
  f.panel.element.open = true;
  const saved = f.panel.exportState();
  assert.equal('workflows' in saved, false);
  const restored = f.make(); t.after(() => restored.dispose());
  assert.equal(restored.restoreState(saved), true); await settle();
  assert.equal(f.calls.at(-1).mode, 'active');
  assert.equal(restored.exportState().open, true);
  assert.match(restored.element.textContent, /Live work is unavailable/);
});

test('suspended chooser ignores an in-flight page and resumes with a fresh request', async t => {
  const oldDocument = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag), visibilityState: 'visible' };
  t.after(() => { globalThis.document = oldDocument; });
  const pending = [];
  const panel = createWorkflowDirectoryPanel({ orchestratorClient: {
    listWorkflowDirectory(args) { return new Promise(resolve => pending.push({ args, resolve })); }
  } });
  t.after(() => panel.dispose());
  panel.element.open = true; panel.element.fire('toggle');
  panel.suspend();
  assert.equal(pending[0].args.signal.aborted, true);
  pending[0].resolve({ workflows: [row('stale')] }); await settle();
  assert.doesNotMatch(panel.element.textContent, /stale/);
  panel.resume(); assert.equal(pending.length, 2);
  pending[1].resolve({ mode: 'newest', available: true, workflows: [row('fresh')],
    nextCursor: null, hasMore: false, scannedCount: 1, failedCount: 0, incomplete: false });
  await settle(); assert.match(panel.element.textContent, /fresh/);
});
