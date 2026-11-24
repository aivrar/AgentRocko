import assert from 'node:assert/strict';
import test from 'node:test';
import {createComfyExtensionSearch} from '../../src/agent_rocko/ui/comfy-extension-search.js';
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
const result = query => ({catalog_revision: 'a'.repeat(64), query, node_class: query, stale: true, warning: 'offline', total_matches: 1, skipped_entries: 0, effects: {installs_code: false, changes_dependencies: false},
  entries: [{catalog_key: 'b'.repeat(64), title: '<script>plain text</script>', description: 'Description', repository: 'https://github.com/Example/Nodes', provided_nodes: [query], provided_node_count: 1, declared_node_match: true}]});

test('finding a missing node preserves its exact class and reports stale registry claims without installation', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = [];
  try {
    const client = new ComfyClient({invoke: async(path, options) => {calls.push(options.body); return result(options.body.query);}});
    const panel = createComfyExtensionSearch(client);
    assert.deepEqual(calls, []);
    await panel.findNode('ExactCase');
    assert.equal(calls[0].node_class, 'ExactCase');
    assert.match(panel.element.textContent, /Cached snapshot: offline/);
    assert.match(panel.element.textContent, /<script>plain text<\/script>/);
    assert.match(panel.element.textContent, /do not prove compatibility/);
    assert.match(panel.element.textContent, /not available in this view/);
    assert.equal(panel.element.open, true);
    panel.dispose();
  } finally {globalThis.document = previous;}
});

test('leaving search aborts observation and ignores late catalog results', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let finish, signal;
  try {
    const panel = createComfyExtensionSearch({searchExtensions: (_, options) => {signal = options.signal; return new Promise(resolve => {finish = resolve;});}});
    const pending = panel.findNode('Example');
    panel.suspend(); assert.equal(signal.aborted, true);
    finish(result('Example')); await pending;
    assert.doesNotMatch(panel.element.textContent, /plain text/);
  } finally {globalThis.document = previous;}
});
