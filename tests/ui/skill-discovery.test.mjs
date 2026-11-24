import test from 'node:test';
import assert from 'node:assert/strict';
import { GovernanceClient } from '../../src/agent_rocko/ui/governance-client.js';
import { createSkillCandidatePanel } from '../../src/agent_rocko/ui/skill-candidate-panel.js';

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.listeners = new Map(); this.attributes = new Map(); this._text = ''; this._value = ''; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  get options() { return this.children.filter(child => child.tagName === 'OPTION'); }
  set value(value) { this._value = value; }
  get value() { return this.tagName === 'SELECT' ? (this.options.find(option => option.value === this._value) ?? this.options[0])?.value ?? '' : this._value; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  addEventListener(name, fn) { this.listeners.set(name, fn); }
  async send(name) { await this.listeners.get(name)?.({ preventDefault() {} }); }
}
const walk = node => [node, ...node.children.flatMap(walk)];
const field = (panel, name) => walk(panel.element).find(node => node.attributes.get('aria-label') === name);
const button = (panel, name) => walk(panel.element).find(node => node.tagName === 'BUTTON' && node.textContent === name);
const searchForm = panel => walk(panel.element).find(node => node.tagName === 'FORM' && walk(node).some(item => item.textContent === 'Search skills'));
const row = { entry_id: 'reference:music', skill_id: 'music', source: 'reference', status: 'reference_only',
  description: '<script>Never activate me</script>', fingerprint: 'a'.repeat(64), allowed_roles: [], allowed_role_count: 0,
  required_authorities: [], required_authority_count: 0, required_tools: ['comfy.render'], required_tool_count: 1,
  selected_phases: [], selected_phase_count: 0 };
const page = (entries = [row], cursor = null) => ({ schema_version: 1, entries, next_cursor: cursor,
  instructions_included: false, activation_performed: false, unavailable_sources: [] });
const setup = client => { globalThis.document = { createElement: tag => new Element(tag) }; return createSkillCandidatePanel({ governanceClient: client, owner: 'rocko' }); };

test('catalog sends scoped filters and renders metadata as plain text without enabling anything', async () => {
  const calls = [];
  const client = new GovernanceClient({ invoke: async (path, options) => { calls.push({ path, options }); return page(); } });
  const panel = setup(client); panel.update(null);
  field(panel, 'Search skills by name or purpose').value = 'music';
  field(panel, 'Skill source').value = 'reference';
  await searchForm(panel).send('submit');
  assert.equal(calls.length, 1); assert.equal(calls[0].options.method, 'GET');
  const query = new URL(calls[0].path, 'http://localhost').searchParams;
  assert.equal(query.get('capsule_id'), 'rocko'); assert.equal(query.get('action'), 'skill_catalog');
  assert.equal(query.get('query'), 'music'); assert.equal(query.get('source'), 'reference');
  assert.match(panel.element.textContent, /reference \/ reference_only/);
  assert.match(panel.element.textContent, /<script>Never activate me<\/script>/);
  assert.ok(walk(panel.element).some(item => item.tagName === 'P' && item.textContent === row.description));
  assert.equal(walk(panel.element).filter(item => item.tagName === 'SCRIPT').length, 0);
  assert.match(panel.element.textContent, /Tools: comfy.render/);
});

test('empty scan pages continue and changing filters resets the cursor', async () => {
  const reads = [];
  const panel = setup({ skillCatalog: async (owner, options) => { reads.push(options); return reads.length === 1 ? page([], 'cursor-1') : page(); } });
  await searchForm(panel).send('submit');
  assert.match(panel.element.textContent, /bounded scan/); assert.equal(button(panel, 'Next skills').hidden, false);
  await button(panel, 'Next skills').send('click');
  assert.equal(reads[1].cursor, 'cursor-1');
  field(panel, 'Skill source').value = 'builtin'; await field(panel, 'Skill source').send('input');
  assert.equal(button(panel, 'Next skills').hidden, true);
  await searchForm(panel).send('submit');
  assert.equal(reads[2].cursor, null); assert.equal(reads[2].source, 'builtin');
});

test('query changes and disposal fence late responses without background polling', async () => {
  let finish, calls = 0;
  const panel = setup({ skillCatalog: () => { calls++; return new Promise(resolve => { finish = resolve; }); } });
  panel.update(null); assert.equal(calls, 0);
  const running = searchForm(panel).send('submit');
  field(panel, 'Search skills by name or purpose').value = 'speech';
  await field(panel, 'Search skills by name or purpose').send('input');
  finish(page()); await running;
  assert.doesNotMatch(panel.element.textContent, /<script>/);
  const again = searchForm(panel).send('submit'); panel.dispose(); finish(page()); await again;
  assert.doesNotMatch(panel.element.textContent, /<script>/); assert.equal(calls, 2);
});

test('candidate keyword search reaches the backend and rejects oversized queries before requests', async () => {
  const calls = [];
  const client = new GovernanceClient({ invoke: async path => { calls.push(path); return { candidates: [],
    next_after_package_id: null, retained_count: 0, retained_limit: 128 }; } });
  const panel = setup(client);
  field(panel, 'Search saved proposals').value = 'renderer';
  field(panel, 'Include archived candidates').checked = false;
  await button(panel, 'Refresh candidates').send('click');
  assert.equal(new URL(calls[0], 'http://localhost').searchParams.get('query'), 'renderer');
  await assert.rejects(client.skillCandidates('rocko', { query: 'x'.repeat(513) }), /bounded/);
  await assert.rejects(client.skillCatalog('rocko', { source: 'secret' }), /Unknown/);
  assert.equal(calls.length, 1);
});

test('suspending an unfinished search leaves controls usable when the panel returns', async () => {
  let finish;
  const panel = setup({ skillCatalog: () => new Promise(resolve => { finish = resolve; }) });
  const pending = searchForm(panel).send('submit');
  assert.equal(button(panel, 'Search skills').disabled, true);
  panel.suspend();
  assert.equal(button(panel, 'Search skills').disabled, false);
  assert.equal(button(panel, 'Next skills').disabled, false);
  finish(page()); await pending;
  assert.doesNotMatch(panel.element.textContent, /<script>/);
});

test('client refuses unexpected activation or malformed catalog metadata', async () => {
  for (const value of [{ ...page(), activation_performed: true },
    page([{ ...row, fingerprint: 'bad' }]), page([{ ...row, required_tool_count: -1 }])]) {
    const client = new GovernanceClient({ invoke: async () => value });
    await assert.rejects(client.skillCatalog('rocko'));
  }
});
