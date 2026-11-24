import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { OrchestratorClient } from '../../src/agent_rocko/ui/orchestrator-client.js';
import { createOrchestrationRunPanel } from '../../src/agent_rocko/ui/orchestration-run-panel.js';

// Exact parent-published response from a completed native nested-team trial.
// Keep the host's event references and tool receipt shape, not a parallel mock schema.
test('child evidence accepts the real host-published nested lifecycle contract', async () => {
  const { receipt, payload } = JSON.parse(readFileSync(new URL('./fixtures/nested-lifecycle-response.json', import.meta.url), 'utf8'));
  const client = new OrchestratorClient({ async invoke() { return payload; } });
  const result = await client.readExecutionEvidence(receipt.operation_id, receipt.workload_id, receipt);
  assert.deepEqual(result.evidence.binding.nested_return.continuation_completed,
    receipt.nested_return.continuation_completed);
  assert.equal(result.evidence.child_workflow.completion.completion.status, 'accepted');
});

function fixture() {
  const artifact = { artifact_id: `sha256:${'a'.repeat(64)}`, sha256: 'a'.repeat(64), size_bytes: 100 };
  const proof = { artifact_id: `sha256:${'b'.repeat(64)}`, sha256: 'b'.repeat(64), size_bytes: 5000 };
  const childCompletion = { stream_id: 'operation/child', event_id: 'child-done', event_hash: 'd'.repeat(64) };
  const continuationCompleted = { stream_id: 'session/delegate', event_id: 'return-done', event_hash: 'e'.repeat(64) };
  const nested = { evidence: proof, suspension_evidence_sha256: 'c'.repeat(64),
    child_completion: childCompletion, continuation_completed: continuationCompleted,
    continuation_operation_id: 'return-run' };
  const receipt = { operation_id: 'run', workload_id: 'parent', capsule_id: 'delegate', role: 'worker',
    routing_phase: 'operation.orchestration.worker', attempt: 1, artifact, nested_return: nested };
  const evidence = { schema_version: 1, instruction_authority: false,
    binding: { ...receipt, output_sha256: artifact.sha256, nested_return: { ...nested } },
    child_workflow: { workflow_id: 'child', owner_capsule_id: 'delegate',
      original_workloads: [{ workload_id: 'writer', capsule_id: 'worker', role: 'worker' },
        { workload_id: 'review', capsule_id: 'reviewer', role: 'reviewer' }],
      completion: { source: childCompletion, completion: { status: 'accepted' } },
      outputs: { writer: { workload_id: 'writer', role: 'worker', artifact },
        review: { workload_id: 'review', role: 'reviewer', artifact, review: { verdict: 'approved' } } } },
    first_segment: { tools: { calls: [{ tool_id: '<script>saved tool</script>', status: 'failed', error_code: 'tool.invalid' }] } },
    continuation: { completed: continuationCompleted, tools: { calls: [] } },
    coverage: 'Saved host and AR tool events. CLI internal actions are not observed.' };
  return { receipt, payload: { schema_version: 1, scope: 'parent_published_output', operation_id: 'run',
    workload_id: 'parent', artifact: proof, evidence } };
}

test('child evidence is an explicit GET with exact saved identity and cancellation ownership', async () => {
  const { receipt, payload } = fixture();
  const calls = [], controller = new AbortController();
  const client = new OrchestratorClient({ async invoke(path, options) { calls.push({ path, options }); return payload; } });
  const result = await client.readExecutionEvidence('run', 'parent', receipt, { signal: controller.signal });
  assert.equal(result.evidence.child_workflow.completion.completion.status, 'accepted');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].options.method, 'GET');
  assert.equal(calls[0].options.signal, controller.signal);
  const query = new URL(calls[0].path, 'http://test').searchParams;
  assert.deepEqual(Object.fromEntries(query), { action: 'output_evidence', operation_id: 'run', workload_id: 'parent' });
});

for (const [name, mutate] of [
  ['operation', p => { p.operation_id = 'other'; }],
  ['artifact', p => { p.artifact = { ...p.artifact, sha256: 'd'.repeat(64), artifact_id: `sha256:${'d'.repeat(64)}` }; }],
  ['attempt', p => { p.evidence.binding.attempt += 1; }],
  ['output hash', p => { p.evidence.binding.output_sha256 = 'd'.repeat(64); }],
  ['authority', p => { p.evidence.instruction_authority = true; }],
  ['return', p => { p.evidence.binding.nested_return.continuation_operation_id = 'other'; }],
  ['uncompleted return', p => { p.evidence.binding.nested_return.continuation_completed = false; }],
  ['boolean completion', p => { p.evidence.binding.nested_return.continuation_completed = true; }],
  ['child completion event', p => { p.evidence.binding.nested_return.child_completion.event_id = 'other'; }],
  ['return completion event', p => { p.evidence.binding.nested_return.continuation_completed.event_hash = 'f'.repeat(64); }],
  ['return completion stream', p => { p.evidence.binding.nested_return.continuation_completed.stream_id = 'session/other'; }],
  ['missing completion event', p => { delete p.evidence.binding.nested_return.continuation_completed.event_id; }],
  ['return evidence event', p => { p.evidence.continuation.completed = { ...p.evidence.continuation.completed, event_id: 'other' }; }],
  ['child evidence event', p => { p.evidence.child_workflow.completion.source = { ...p.evidence.child_workflow.completion.source, event_id: 'other' }; }],
  ['oversize', p => { p.evidence.extra = 'x'.repeat(128*1024); }],
  ['task count', p => { p.evidence.child_workflow.original_workloads = Array(65).fill({}); }],
  ['tool count', p => { p.evidence.first_segment.tools.calls = Array(65).fill({}); }],
  ['review', p => { p.evidence.child_workflow.outputs.review.review.verdict = 'imaginary'; }],
]) {
  test(`child evidence rejects crossed or malformed ${name}`, async () => {
    const { receipt, payload } = fixture();
    const changed = structuredClone(payload); mutate(changed);
    const client = new OrchestratorClient({ async invoke() { return changed; } });
    await assert.rejects(client.readExecutionEvidence('run', 'parent', receipt));
  });
}

test('oversized declared evidence is rejected before a request', async () => {
  const { receipt } = fixture();
  receipt.nested_return.evidence.size_bytes = 128*1024+1;
  const client = new OrchestratorClient({ async invoke() { assert.fail('No request expected'); } });
  await assert.rejects(client.readExecutionEvidence('run', 'parent', receipt));
});

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this._text = ''; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; this._text = ''; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(''); }
  setAttribute() {}
  addEventListener(type, callback) { this.listeners.set(type, callback); }
  click() { if (!this.disabled) return this.listeners.get('click')?.(); }
}
const walk = node => [node, ...node.children.flatMap(walk)];
const button = (root, title) => walk(root).find(n => n.tagName === 'button' && n.textContent === title);
function panel(t, readEvidence) {
  const old = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = old; });
  const { receipt, payload } = fixture();
  const data = { operation: { operation_id: 'run', status: 'completed', workloads: [
    { workload_id: 'parent', owner_capsule_id: 'delegate', state: 'completed', attempt: 1 } ] },
    outputs: { parent: receipt } };
  return { payload, root: createOrchestrationRunPanel(data, async () => assert.fail('Unrequested output'), readEvidence) };
}

test('inspection shows saved child review and tool failures without dispatch or automatic reads', async t => {
  let resolve, calls = 0;
  const { root, payload } = panel(t, () => { calls++; return new Promise(done => { resolve = done; }); });
  assert.equal(calls, 0);
  const pending = button(root, 'Inspect child work').click();
  assert.equal(calls, 1);
  assert.ok(walk(root).filter(n => n.tagName === 'button').every(n => n.disabled));
  button(root, 'Inspect child work').click();
  assert.equal(calls, 1);
  assert.match(root.textContent, /Reading saved child evidence/);
  resolve(payload); await pending;
  assert.match(root.textContent, /accepted · 2 child tasks/);
  assert.match(root.textContent, /Review approved/);
  assert.match(root.textContent, /tool.invalid/);
  assert.match(root.textContent, /CLI internal actions are not observed/);
  assert.equal(walk(root).some(n => n.tagName === 'script'), false);
  assert.equal(button(root, 'Inspect child work').hidden, true);
  assert.equal(button(root, 'Read output').disabled, false);
});

for (const outcome of ['failed', 'cancelled']) {
  test(`a ${outcome} evidence read keeps controls usable and does not claim completion`, async t => {
    const { root } = panel(t, async () => {
      if (outcome === 'failed') throw new Error('Saved evidence could not be verified');
      return null;
    });
    await button(root, 'Inspect child work').click();
    assert.equal(button(root, 'Inspect child work').disabled, false);
    assert.doesNotMatch(root.textContent, /Parent resumed/);
    if (outcome === 'failed') {
      assert.match(root.textContent, /Saved evidence could not be verified/);
      assert.ok(walk(root).some(n => n.className === 'inline-error' && !n.hidden));
    }
  });
}
