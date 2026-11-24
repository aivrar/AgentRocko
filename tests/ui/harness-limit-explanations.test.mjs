import test from 'node:test';
import assert from 'node:assert/strict';
import { createOrchestrationRunPanel } from '../../src/agent_rocko/ui/orchestration-run-panel.js';
import { HARNESS_LIMIT_EXPLANATIONS, requestFailureExplanation } from '../../src/agent_rocko/ui/saved-chat-activity.js';

// Source281: a task stopped by a size limit AR enforces says which limit and what to do.
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this._text = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; this._text = ''; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(''); }
  setAttribute() {}
  addEventListener(type, handler) { this.listeners.set(type, handler); }
}

for (const code of Object.keys(HARNESS_LIMIT_EXPLANATIONS)) test(`a task stopped by ${code} explains it`, t => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = previous; });
  const root = createOrchestrationRunPanel({ operation: { operation_id: 'run', status: 'failed', workloads: [
    { workload_id: 'review', owner_capsule_id: 'reviewer', state: 'failed', attempt: 1,
      failure_reason: `executor_error:${code}` }] }, outputs: {} },
    () => assert.fail('Display must not dispatch another request'));
  assert.ok(root.textContent.includes(HARNESS_LIMIT_EXPLANATIONS[code]));
  assert.doesNotMatch(root.textContent, /This task did not finish\. See the saved diagnostics/);
  assert.ok(root.textContent.includes(`executor_error:${code}`));  // The exact reason stays in Failure details.
});

test('other codes keep their own explanations', () => {
  assert.equal(requestFailureExplanation('ValueError'), null);
  assert.match(requestFailureExplanation('timeout'), /stopped responding/);
  assert.equal(requestFailureExplanation('toString'), null);  // Own keys only, not inherited ones.
});
