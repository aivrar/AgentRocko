import assert from 'node:assert/strict';
import test from 'node:test';
import {createExtensionInstallControls, createExtensionPublicationHistory} from '../../src/agent_rocko/ui/comfy-extension-publications.js';

class Node {
  constructor(tag) {Object.assign(this, {tag, children: [], listeners: {}, value: '', _text: ''});}
  set textContent(value) {this._text = value; this.children = [];}
  get textContent() {return this._text + this.children.map(n => n.textContent).join('');}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this.children = nodes;}
  setAttribute() {}
  addEventListener(name, fn) {this.listeners[name] = fn;}
}
const nodes = node => [node, ...node.children.flatMap(nodes)];
const button = (panel, title) => nodes(panel.element).find(n => n.tag === 'button' && n.textContent === title);
const job = {operation_id: `extension-${'a'.repeat(40)}`, request: {repository: 'https://github.com/example/nodes'}};
const plan = {review_sha256: 'b'.repeat(64), target_name: 'nodes.disabled', old: null,
  new: {size_bytes: 123}, can_apply: true, dependencies: {blockers: []}};

test('installation needs review, changed controls invalidate it, and dependency blockers have no apply action', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let response = plan, panel;
  try {
    panel = createExtensionInstallControls({extensionPublication: async(action, payload) => {calls.push({action, payload}); return response;}}, job);
    assert.equal(button(panel, 'Apply installation'), undefined);
    await button(panel, 'Review installation').listeners.click();
    assert.ok(button(panel, 'Apply installation'));
    const enabled = nodes(panel.element).find(n => n.type === 'checkbox');
    enabled.checked = true; enabled.listeners.change();
    assert.equal(button(panel, 'Apply installation'), undefined);
    response = {...plan, can_apply: false, dependencies: {blockers: [{source: 'requirements.txt', detail: 'Missing package'}]}};
    await button(panel, 'Review installation').listeners.click();
    assert.equal(button(panel, 'Apply installation'), undefined);
    assert.match(panel.element.textContent, /Installation is blocked/);
    response = plan;
    await button(panel, 'Review installation').listeners.click();
    await button(panel, 'Apply installation').listeners.click();
    assert.equal(calls.at(-1).payload.expected_sha256, plan.review_sha256);
    assert.equal(calls.at(-1).payload.enabled, true);
    assert.match(panel.element.textContent, /Start Comfy to verify/);
  } finally {panel?.dispose(); globalThis.document = previous;}
});

test('snapshot cleanup is reviewed separately from rollback and retains exact confirmation identity', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let panel;
  const transaction_id = 'c'.repeat(64);
  try {
    panel = createExtensionPublicationHistory({extensionPublication: async(action, payload) => {
      calls.push({action, payload});
      if (action === 'publications') return {transactions: [{transaction_id, name: 'nodes', phase: 'completed', component: {commit: 'd'.repeat(40)}}], limit: 16, recovery_required: false};
      return {transaction_id, review_sha256: 'e'.repeat(64), size_bytes: 1024};
    }});
    await button(panel, 'Refresh updates').listeners.click();
    await button(panel, 'Review snapshot deletion').listeners.click();
    assert.equal(calls.at(-1).action, 'snapshot_review');
    assert.match(panel.element.textContent, /Installed extensions stay unchanged/);
    await button(panel, 'Delete snapshot').listeners.click();
    const applied = calls.find(call => call.action === 'snapshot_discard');
    assert.deepEqual(applied.payload, {transaction_id, expected_sha256: 'e'.repeat(64), confirmed: true});
    assert.ok(!calls.some(call => call.action === 'rollback'));
  } finally {panel?.dispose(); globalThis.document = previous;}
});

test('leaving an installation view cancels observation and cannot apply a late review', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let panel, finish, signal;
  try {
    panel = createExtensionInstallControls({extensionPublication: (_action, _payload, options) => {
      signal = options.signal; return new Promise(resolve => {finish = resolve;});
    }}, job);
    const pending = button(panel, 'Review installation').listeners.click();
    assert.ok(panel.busy()); panel.suspend(); assert.ok(signal.aborted);
    finish(plan); await pending;
    assert.equal(button(panel, 'Apply installation'), undefined);
  } finally {panel?.dispose(); globalThis.document = previous;}
});

test('node verification selects a matching installed update and exact running instance without executing a workflow', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let panel;
  const transaction_id = 'e'.repeat(64), commit = 'f'.repeat(40);
  try {
    panel = createExtensionInstallControls({instances: async() => ({instances: [{instance_id: 'comfyui.main', generation: 3}]}),
      extensionPublication: async(action, payload) => {
        calls.push({action, payload});
        if (action === 'publications') return {transactions: [{transaction_id, name: 'nodes', phase: 'completed',
          component: {repository: job.request.repository, commit, extras: []}}]};
        return {all_nodes_available: true, instance_generation: 3, nodes: [{class_type: 'ExactCase', status: 'available', python_module: 'custom_nodes.nodes'}]};
      }}, {...job, commit, request: {...job.request, extras: [], expected_nodes: ['ExactCase']}});
    await button(panel, 'Refresh instances').listeners.click();
    await button(panel, 'Check nodes').listeners.click();
    assert.deepEqual(calls.at(-1), {action: 'verify', payload: {operation_id: job.operation_id, transaction_id,
      instance_id: 'comfyui.main', node_classes: ['ExactCase']}});
    assert.match(panel.element.textContent, /registered by this extension in generation 3/);
    assert.match(panel.element.textContent, /Workflow execution still needs its own check/);
  } finally {panel?.dispose(); globalThis.document = previous;}
});
