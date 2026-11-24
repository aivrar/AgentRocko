import test from 'node:test';
import assert from 'node:assert/strict';
import { createOrchestrationRunPanel } from '../../src/agent_rocko/ui/orchestration-run-panel.js';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this._text = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; this._text = ''; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(''); }
  setAttribute() {}
  addEventListener(type, handler) { this.listeners.set(type, handler); }
  click() { if (!this.disabled) this.listeners.get('click')?.(); }
}
const walk = n => [n, ...n.children.flatMap(walk)];
const buttons = (root, title) => walk(root).filter(n => n.tagName === 'button' && n.textContent === title);
const settle = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };

for (const state of ['failed', 'running']) test(`${state} workers show retained identities without another read or action`, t => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = previous; });
  const root = createOrchestrationRunPanel({
    operation: { operation_id: 'run', status: 'failed', workloads: [
      { workload_id: 'author', owner_capsule_id: 'writer', state, attempt: 1 }
    ] }, outputs: {}, partial_work: { notice: 'No exact approval was recorded for reviewer: application.self_build.review.', tool_receipts: [
      { workload_id: 'author', tool_id: 'application.self_build.prepare_saved', status: 'succeeded',
        receipt_sha256: 'a'.repeat(64), observed_build_result: { candidate_id: 'candidate-existing' } }
    ] }
  }, () => assert.fail('Displaying saved work must not dispatch another request'));
  assert.match(root.textContent, /No exact approval was recorded for reviewer: application.self_build.review/);
  if (state === 'failed') {
    assert.match(root.textContent, /No final output saved/);
    assert.match(root.textContent, /Work was saved before this task stopped/);
    assert.match(root.textContent, /Saved actions \(1\)/);
  } else {
    assert.match(root.textContent, /Task is running/);
    assert.match(root.textContent, /Recent actions \(1\)/);
    assert.doesNotMatch(root.textContent, /this task stopped/);
    assert.equal(walk(root).find(n => n.tagName === 'details').open, true);
  }
  assert.match(root.textContent, /Candidate: candidate-existing/);
  assert.equal(buttons(root, 'Read output').length, 0);
});

test('saved reviews are visible; paging is bounded, explicit and keeps errors beside the output', async t => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = previous; });
  const artifact = { sha256: 'a'.repeat(64) };
  const data = { operation: { operation_id: 'run', status: 'completed', workloads: [
    { workload_id: 'worker', owner_capsule_id: 'writer', state: 'completed', attempt: 1 },
    { workload_id: 'review', owner_capsule_id: 'reviewer', state: 'completed', attempt: 1 }
  ] }, outputs: {
    worker: { artifact, role: 'worker' }, review: { artifact, role: 'reviewer', review: { verdict: 'rejected' } }
  }, output_pages: {
    worker: { offset: 0, content: 'First chunk', complete: false, next_offset: 11 },
    review: { offset: 0, complete: true, content: JSON.stringify({ schema_version: 2, verdict: 'rejected', summary: 'Missing cancellation check.', blocking_findings: [{ explanation: '<script>Never execute saved output</script>' }], suggested_tasks: [] }) }
  } };
  const calls = [];
  let resolve;
  const root = createOrchestrationRunPanel(data, (id, ref, offset) => {
    calls.push({ id, ref, offset });
    return new Promise(done => { resolve = done; });
  });
  assert.match(root.textContent, /2 saved outputs/);
  assert.match(root.textContent, /Review · rejected/);
  assert.match(root.textContent, /Missing cancellation check/);
  assert.match(root.textContent, /Blocking findings/);
  assert.doesNotMatch(root.textContent, /Cleanup.*Not confirmed|0 outputs/);
  assert.equal(calls.length, 0);
  assert.ok(walk(root).filter(n => n.className === 'inline-error').every(n => n.hidden));
  assert.equal(walk(root).filter(n => n.tagName === 'script').length, 0);
  buttons(root, 'Next page')[0].click();
  assert.deepEqual(calls, [{ id: 'worker', ref: artifact, offset: 11 }]);
  assert.ok(walk(root).filter(n => n.tagName === 'button').every(n => n.disabled));
  resolve({ offset: 11, content: 'Last chunk', complete: true, next_offset: null });
  await settle();
  assert.match(root.textContent, /Last chunk/);
  assert.doesNotMatch(root.textContent, /First chunk/);
  assert.equal(buttons(root, 'Next page')[0].disabled, true);
  assert.equal(buttons(root, 'First page')[0].disabled, false);
  const failed = createOrchestrationRunPanel({ ...data, output_pages: {} }, async () => { throw new Error('Content permission denied'); });
  buttons(failed, 'Read output')[0].click(); await settle();
  assert.match(failed.textContent, /Content permission denied/);
  assert.equal(walk(failed).find(n => n.className === 'inline-error').hidden, false);
  assert.equal(buttons(failed, 'Read output')[0].disabled, false);
});


test('host test output is explicitly labelled without claiming the tests passed', t => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = previous; });
  const root = createOrchestrationRunPanel({operation:{operation_id:'run', status:'completed',
    workloads:[{workload_id:'tests', owner_capsule_id:'worker', state:'completed', attempt:1}]},
    outputs:{tests:{role:'worker', execution_kind:'workspace_test', artifact:{sha256:'a'.repeat(64)}}}},
    () => assert.fail('Display must not run a test or model'));
  assert.match(root.textContent, /Host test: exact granted command; no model call/);
  assert.match(root.textContent, /does not mean the tests passed/);
});
