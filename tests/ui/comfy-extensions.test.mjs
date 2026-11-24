import assert from 'node:assert/strict';
import test from 'node:test';
import {createComfyExtensionsPanel} from '../../src/agent_rocko/ui/comfy-extensions-panel.js';
import {ComfyClient} from '../../src/agent_rocko/ui/comfy-client.js';

class Node {
  constructor(tag) { Object.assign(this, {tag, children: [], listeners: {}, _text: ''}); }
  set textContent(value) {this._text = value; this.children = [];}
  get textContent() {return this._text + this.children.map(n => n.textContent).join('');}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this.children = nodes;}
  setAttribute() {}
  addEventListener(name, handler) {this.listeners[name] = handler;}
}
function find(root, label) {if (root.tag === 'button' && root.textContent === label) return root; for (const child of root.children) {const found = find(child, label); if (found) return found;} return null;}
const flush = () => new Promise(resolve => setImmediate(resolve));

test('update and repair retain custom package name, extras and exact installed repair revision', async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let panel;
  const component = {repository: 'https://github.com/example/upstream', commit: 'a'.repeat(40), extras: ['video']};
  try {
    panel = createComfyExtensionsPanel(new ComfyClient({invoke: async(path, {body}) => {
      calls.push(body);
      if (body.action === 'extensions') return {extensions: [
        {name: 'Local-name.disabled', can_toggle: true, enabled: false, origin: 'state', component},
        {name: 'Damaged', can_toggle: true, enabled: true, origin: 'state', component_error: 'Saved source identity is unreadable.'},
      ]};
      if (body.action === 'extension_jobs') return {jobs: [], limit: 16};
      return {operation_id: `extension-${'b'.repeat(40)}`, state: 'queued'};
    }}));
    find(panel.element, 'Inspect extensions').listeners.click(); await flush();
    assert.match(panel.element.textContent, /Saved source identity is unreadable/);
    find(panel.element, 'Prepare repair').listeners.click();
    assert.equal(calls.length, 1); // Filling the review does not acquire or mutate.
    await find(panel.element, 'Prepare source').listeners.click();
    const repair = calls.find(row => row.action === 'extension_prepare');
    assert.equal(repair.ref, component.commit);
    assert.equal(repair.package_name, 'Local-name');
    assert.deepEqual(repair.extras, ['video']);
    find(panel.element, 'Prepare update').listeners.click();
    await find(panel.element, 'Prepare source').listeners.click();
    const update = calls.filter(row => row.action === 'extension_prepare').at(-1);
    assert.equal(update.ref, null); assert.equal(update.package_name, 'Local-name');
    assert.notEqual(update.idempotency_key, repair.idempotency_key);
  } finally {panel?.dispose(); globalThis.document = previous;}
});

test('extension controls review first, preserve exact identity, show failure and never load on draw', async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: tag => new Node(tag)};
  const requests = [];
  const plan = {name: 'Example', enabled: false, target_name: 'Example.disabled', review_sha256: 'a'.repeat(64), entry_count: 2, size_bytes: 10};
  let blocked = true;
  const client = new ComfyClient({invoke: async(path, options) => {
    requests.push(options.body);
    if (options.body.action === 'extensions') return {extensions: [{name: 'Example', enabled: true, origin: 'state', can_toggle: true}, {name: 'omni_bridge', enabled: true, origin: 'bundled', can_toggle: false, reason: 'Required AR bridge'}]};
    if (options.body.action === 'extension_review') return plan;
    if (blocked) throw new Error('Stop all Comfy instances');
    return {...plan, changed: true};
  }});
  try {
    const panel = createComfyExtensionsPanel(client);
    assert.equal(requests.length, 0);
    find(panel.element, 'Inspect extensions').listeners.click(); await flush();
    find(panel.element, 'Review disable').listeners.click(); await flush();
    assert.deepEqual(requests.map(row => row.action), ['extensions', 'extension_review']);
    find(panel.element, 'Disable extension').listeners.click(); await flush();
    assert.match(panel.element.textContent, /Stop all Comfy instances/);
    blocked = false;
    find(panel.element, 'Disable extension').listeners.click(); await flush();
    assert.deepEqual(requests.at(-1), {action: 'extension_toggle', name: 'Example', enabled: false, expected_sha256: plan.review_sha256, confirmed: true});
    assert.ok(find(panel.element, 'Review enable'));
    assert.match(panel.element.textContent, /next start|Start Comfy/);
    panel.dispose();
  } finally {globalThis.document = previous;}
});

test('leaving extensions aborts the pending read and suppresses stale results', async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: tag => new Node(tag)};
  let finish, signal;
  try {
    const panel = createComfyExtensionsPanel({extensions: options => {signal = options.signal; return new Promise(resolve => {finish = resolve;});}});
    find(panel.element, 'Inspect extensions').listeners.click();
    panel.suspend(); assert.equal(signal.aborted, true);
    finish({extensions: [{name: 'stale-result', enabled: true, origin: 'state', can_toggle: true}]}); await flush();
    assert.doesNotMatch(panel.element.textContent, /stale-result/);
  } finally {globalThis.document = previous;}
});

test('removal, restore and permanent deletion each require their own reviewed identity', async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: tag => new Node(tag)};
  const requests = [];
  const client = new ComfyClient({invoke: async(path, options) => {
    const body = options.body; requests.push(body);
    if (body.action === 'extensions') return {extensions: [{name: 'Example.disabled', enabled: false, origin: 'state', can_toggle: true}], removed_extensions: []};
    const plan = {name: body.name, operation: body.operation, review_sha256: body.operation === 'purge' ? 'b'.repeat(64) : 'a'.repeat(64), size_bytes: 10, entry_count: 2};
    if (body.action === 'extension_lifecycle_review') return plan;
    assert.equal(body.action, 'extension_lifecycle_apply');
    assert.equal(body.expected_sha256, plan.review_sha256);
    assert.equal(body.confirmed, true);
    return {...plan, changed: true};
  }});
  try {
    const panel = createComfyExtensionsPanel(client);
    const click = async label => {assert.ok(find(panel.element, label), label); find(panel.element, label).listeners.click(); await flush();};
    await click('Inspect extensions');
    for (const [review, apply] of [['Review removal', 'Remove extension'], ['Review restore', 'Restore extension'], ['Review removal', 'Remove extension'], ['Review deletion', 'Delete files']]) {
      const count = requests.length;
      await click(review);
      assert.equal(requests.length, count + 1);
      assert.equal(requests.at(-1).action, 'extension_lifecycle_review');
      await click(apply);
    }
    assert.match(panel.element.textContent, /Extension files deleted/);
    assert.equal(find(panel.element, 'Review restore'), null);
    assert.equal(find(panel.element, 'Review removal'), null);
    panel.dispose();
  } finally {globalThis.document = previous;}
});

test('an interrupted deletion cannot offer restoration of partial code', async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: tag => new Node(tag)};
  try {
    const panel = createComfyExtensionsPanel({extensions: async () => ({extensions: [], removed_extensions: [{name: 'Partial.py', can_toggle: true, incomplete_deletion: true}]})});
    find(panel.element, 'Inspect extensions').listeners.click(); await flush();
    assert.equal(find(panel.element, 'Review restore'), null);
    assert.ok(find(panel.element, 'Review deletion'));
    assert.match(panel.element.textContent, /partial copy cannot be restored/);
    panel.dispose();
  } finally {globalThis.document = previous;}
});

test('optional dependency features are explicitly selected and never installed by inspection', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = [];
  function walk(root, predicate) {if (predicate(root)) return root; for (const child of root.children) {const node = walk(child, predicate); if (node) return node;} return null;}
  try {
    const client = new ComfyClient({invoke: async(path, options) => {
      calls.push(options.body);
      if (options.body.action === 'extensions') return {extensions: [{name: 'Example', enabled: true, can_toggle: true, can_inspect_dependencies: true, origin: 'state'}]};
      return {name: 'Example', review_sha256: 'a'.repeat(64), declared_requirements_satisfied: true, execution_qualified: false,
        environment: {python_full_version: '3.14.7', sys_platform: 'linux'}, blockers: [], warnings: [], available_extras: {video: 1}, effects: {installs_packages: false, runs_extension_code: false}};
    }});
    const panel = createComfyExtensionsPanel(client);
    find(panel.element, 'Inspect extensions').listeners.click(); await flush();
    find(panel.element, 'Check requirements').listeners.click(); await flush();
    assert.deepEqual(calls.at(-1).extras, []);
    const toggle = walk(panel.element, node => node.type === 'checkbox');
    toggle.checked = true; toggle.listeners.change();
    find(panel.element, 'Check requirements').listeners.click(); await flush();
    assert.deepEqual(calls.at(-1).extras, ['video']);
    assert.match(panel.element.textContent, /execution still needs verification/);
    assert.match(panel.element.textContent, /No packages installed/);
    panel.dispose();
  } finally {globalThis.document = previous;}
});
