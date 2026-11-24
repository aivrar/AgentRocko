import assert from 'node:assert/strict';
import test from 'node:test';
import {createComfyExtensionPreparations} from '../../src/agent_rocko/ui/comfy-extension-preparations.js';
import {ComfyClient} from '../../src/agent_rocko/ui/comfy-client.js';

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
const job = {operation_id: `extension-${'a'.repeat(40)}`, state: 'prepared', phase: 'prepared', active: false,
  removal_token: 'b'.repeat(64), request: {repository: 'https://github.com/example/nodes'}, message: 'Source prepared'};

test('lost prepare response reuses identity; inspect and discard are distinct actions', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let count = 0, panel;
  try {
    const client = new ComfyClient({invoke: async(path, {body}) => {
      calls.push(body);
      if (body.action === 'extension_prepare' && ++count === 1) throw new Error('Response lost');
      if (body.action === 'extension_jobs') return {jobs: [job], limit: 16};
      if (body.action === 'extension_discard') return {operation_id: job.operation_id, removed: true, installed_extensions_preserved: true};
      return job;
    }});
    panel = createComfyExtensionPreparations(client);
    panel.selectRepository(job.request.repository);
    assert.deepEqual(calls, []);
    await button(panel, 'Prepare source').listeners.click();
    assert.match(panel.element.textContent, /Response lost/);
    await button(panel, 'Prepare source').listeners.click();
    assert.equal(calls[0].idempotency_key, calls[1].idempotency_key);
    assert.ok(button(panel, 'Inspect source'));
    await button(panel, 'Discard preparation').listeners.click();
    assert.equal(calls.filter(c => c.action === 'extension_discard').length, 0);
    assert.match(panel.element.textContent, /Installed extensions stay unchanged/);
    await button(panel, 'Confirm discard').listeners.click();
    // The event handler intentionally starts an asynchronous operation.
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(calls.find(c => c.action === 'extension_discard').removal_token, job.removal_token);
  } finally {panel?.dispose(); globalThis.document = previous;}
});

test('suspension aborts observation without cancelling an owned preparation', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let panel, finish, signal;
  try {
    panel = createComfyExtensionPreparations({extensionPreparation: (action, _, options) => {
      assert.equal(action, 'jobs'); signal = options.signal; return new Promise(resolve => {finish = resolve;});
    }});
    const pending = button(panel, 'Refresh preparations').listeners.click();
    panel.suspend(); assert.equal(signal.aborted, true);
    finish({jobs: [job], limit: 16}); await pending;
    assert.equal(button(panel, 'Inspect source'), undefined);
  } finally {panel?.dispose(); globalThis.document = previous;}
});
