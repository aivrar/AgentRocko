import test from 'node:test';
import assert from 'node:assert/strict';
import { createSkillCandidatePanel } from '../../src/agent_rocko/ui/skill-candidate-panel.js';
import { GovernanceClient } from '../../src/agent_rocko/ui/governance-client.js';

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
const form = panel => walk(panel.element).find(node => node.tagName === 'FORM');
const workflow = (id = 'work') => ({ workflow_id: id, owner_capsule_id: 'rocko', revision: 3,
  status: 'accepted', resource_status: 'clear', outputs: { worker: { role: 'worker', artifact: { sha256: 'a'.repeat(64), size_bytes: 10 } } } });
const result = request => ({ status: 'candidate_saved', activation_performed: false, qualification_performed: false,
  currently_published: false, package_id: 'skill-package.test.123', workflow_id: request.workflow_id, output_sha256: request.expected_output_sha256 });
const draft = panel => {
  field(panel, 'Skill name').value = 'check-results'; field(panel, 'When it helps').value = 'Before retrying.';
  field(panel, 'Proposed steps').value = 'Read the exact saved test result.';
};
const setup = client => { globalThis.document = { createElement: tag => new Element(tag) }; return createSkillCandidatePanel({ governanceClient: client, owner: 'rocko' }); };

test('saved candidate inventory remains reachable without an eligible workflow', async () => {
  const reads = [];
  const panel = setup({ skillCandidates: async (owner, options) => {
    reads.push({ owner, options });
    return { candidates: [], next_after_package_id: null, retained_count: 0, retained_limit: 128 };
  } });
  for (const selection of [null, { ...workflow(), status: 'active' },
    { ...workflow(), owner_capsule_id: 'other' }, { ...workflow(), outputs: {} }]) {
    panel.update(selection);
    assert.equal(panel.element.hidden, false);
    const capture = walk(panel.element).find(node => node.tagName === 'DETAILS' &&
      node.children.some(child => child.tagName === 'SUMMARY' && child.textContent === 'Save a proposed skill'));
    assert.equal(capture.hidden, true);
    await walk(panel.element).find(node => node.textContent === 'Refresh candidates').send('click');
    assert.match(panel.element.textContent, /0 retained/);
  }
  assert.equal(reads.length, 4);
  assert.ok(reads.every(row => row.owner === 'rocko'));
});

test('mounted capture sends exact saved evidence through the real client and claims no activation', async () => {
  const calls = [];
  const client = new GovernanceClient({ invoke: async (path, options) => { calls.push({ path, ...options }); return result(options.body); } });
  const panel = setup(client); panel.update(workflow()); draft(panel); await form(panel).send('submit');
  assert.equal(calls.length, 1); assert.equal(calls[0].path, '/orchestrators/actions');
  assert.equal(calls[0].body.expected_revision, 3); assert.equal(calls[0].body.expected_output_sha256, 'a'.repeat(64));
  assert.match(panel.element.textContent, /does not qualify or activate/);
  assert.ok(!panel.element.textContent.includes('Skill activated'));
});

test('unconfirmed save retries its exact request even after a refresh', async () => {
  const calls = [];
  const panel = setup({ manageOrchestrator: async request => { calls.push(request); if (calls.length === 1) throw new Error('Connection lost'); return result(request); } });
  panel.update(workflow()); draft(panel); await form(panel).send('submit');
  const newer = workflow(); newer.revision = 4; panel.update(newer);
  assert.equal(field(panel, 'Proposed steps').disabled, true);
  await form(panel).send('submit'); assert.deepEqual(calls[1], calls[0]);
});

test('another owner, running work or absent outputs cannot submit', async () => {
  let calls = 0; const panel = setup({ manageOrchestrator: async () => { calls++; } });
  for (const override of [{ owner_capsule_id: 'other' }, { status: 'active' }, { resource_status: 'active' }, { outputs: {} }]) {
    panel.update({ ...workflow(), ...override }); draft(panel); await form(panel).send('submit');
    const capture = walk(panel.element).find(node => node.tagName === 'DETAILS' &&
      node.children.some(child => child.tagName === 'SUMMARY' && child.textContent === 'Save a proposed skill'));
    assert.equal(capture.hidden, true);
    assert.equal(panel.element.hidden, false);
  }
  assert.equal(calls, 0);
});

test('late response from a different selection cannot overwrite its new draft', async () => {
  let finish; const panel = setup({ manageOrchestrator: request => new Promise(resolve => { finish = () => resolve(result(request)); }) });
  panel.update(workflow()); draft(panel); const flight = form(panel).send('submit');
  panel.update(workflow('next')); field(panel, 'Skill name').value = 'new-draft'; finish(); await flight;
  assert.equal(field(panel, 'Skill name').value, 'new-draft'); assert.ok(!panel.element.textContent.includes('skill-package.test.123'));
});

test('already published replay describes the existing publication without activating it again', async () => {
  const panel = setup({ manageOrchestrator: async request => ({ ...result(request), currently_published: true }) });
  panel.update(workflow()); draft(panel); await form(panel).send('submit');
  assert.match(panel.element.textContent, /already has a qualified publication/);
});


test('blocked and cancelled sources show actual status without claiming no review happened', () => {
  const panel = setup({});
  for (const status of ['blocked', 'cancelled']) {
    panel.update({ ...workflow(), status });
    assert.match(panel.element.textContent, new RegExp(`Source work ${status} \\(not accepted\\)`));
    assert.doesNotMatch(panel.element.textContent, /unreviewed/);
    assert.match(panel.element.textContent, /procedure not qualified/);
  }
});

test('an exact duplicate is reported as already saved without new activation', async () => {
  const panel = setup({ manageOrchestrator: async request => ({ ...result(request), replayed: true }) });
  panel.update(workflow()); draft(panel); await form(panel).send('submit');
  assert.match(panel.element.textContent, /Already saved proposed candidate/);
  assert.match(panel.element.textContent, /does not qualify or activate/);
});

test('discarding an unconfirmed draft hides its cleared error', async () => {
  const panel = setup({ manageOrchestrator: async () => { throw new Error('Connection lost'); } });
  panel.update(workflow()); draft(panel); await form(panel).send('submit');
  const alert = walk(panel.element).find(node => node.attributes.get('role') === 'alert');
  assert.equal(alert.hidden, false);
  await walk(panel.element).find(node => node.textContent === 'New draft').send('click');
  assert.equal(alert.textContent, ''); assert.equal(alert.hidden, true);
});


test('candidate inbox reads and archives exact owned evidence without activation', async () => {
  const calls = []; let archived = false;
  const row = { package_id: 'skill-package.check-results.0123456789abcdef', package_sha256: 'b'.repeat(64),
    name: 'check-results', description: 'Before retrying.', archived: false };
  const client = new GovernanceClient({ invoke: async (path, options) => {
    calls.push({ path, options });
    if (options.method === 'POST') {
      assert.equal(options.body.action, 'archive_skill_candidate');
      assert.equal(options.body.expected_package_sha256, row.package_sha256);
      archived = true;
      return { package_id: row.package_id, archived: true, evidence_retained: true, activation_changed: false };
    }
    const query = new URL(path, 'http://localhost').searchParams;
    assert.equal(query.get('capsule_id'), 'rocko');
    return { candidates: query.get('package_id') ? [{ ...row, instructions: '<script>untrusted proposal</script>' }]
        : archived ? [] : [row], next_after_package_id: null, retained_count: 1, retained_limit: 128 };
  } });
  const panel = setup(client); panel.update(null);
  assert.equal(field(panel, 'Include archived candidates').className, 'creator-checkbox');
  field(panel, 'Include archived candidates').checked = false;
  await walk(panel.element).find(node => node.textContent === 'Refresh candidates').send('click');
  await walk(panel.element).find(node => node.textContent === 'Inspect check-results').send('click');
  const displayed = walk(panel.element).find(node => node.tagName === 'PRE');
  assert.equal(displayed.textContent, '<script>untrusted proposal</script>');
  assert.equal(displayed.hidden, false);
  await walk(panel.element).find(node => node.textContent === 'Archive check-results').send('click');
  assert.equal(calls.filter(row => row.options.method === 'POST').length, 1);
  assert.match(panel.element.textContent, /qualified or published evidence is protected/);
  assert.ok(!walk(panel.element).some(node => node.textContent === 'Archive check-results'));
});

test('candidate inbox refuses invalid hashes and ignores a response after disposal', async () => {
  const client = new GovernanceClient({ invoke: async () => ({ candidates: [{ package_id: 'package',
    name: 'proposal', description: 'candidate', archived: false, package_sha256: 'wrong' }],
    next_after_package_id: null, retained_count: 1, retained_limit: 128 }) });
  await assert.rejects(client.skillCandidates('rocko'), /fingerprint/);
  let resolve;
  const panel = setup({ skillCandidates: () => new Promise(done => { resolve = done; }) });
  panel.update(workflow());
  field(panel, 'Include archived candidates').checked = false;
  const pending = walk(panel.element).find(node => node.textContent === 'Refresh candidates').send('click');
  panel.dispose();
  resolve({ candidates: [{ name: 'late', description: 'late', package_id: 'package', archived: false }],
    next_after_package_id: null, retained_count: 1, retained_limit: 128 });
  await pending;
  assert.doesNotMatch(panel.element.textContent, /Archive late/);
});

test('explicit archived deletion requires confirmation and the exact hash', async () => {
  const calls = []; let deleted = false;
  const row = { package_id: 'skill-package.check-results.0123456789abcdef', package_sha256: 'b'.repeat(64),
    name: 'check-results', description: 'Before retrying.', archived: true };
  const client = new GovernanceClient({ invoke: async (path, options) => {
    if (options.method === 'POST') {
      calls.push(options.body); deleted = true;
      return { deleted: true, cleanup_complete: true, activation_changed: false };
    }
    return { candidates: deleted ? [] : [row], next_after_package_id: null,
      retained_count: deleted ? 0 : 1, retained_limit: 128 };
  } });
  const panel = setup(client); panel.update(null);
  await walk(panel.element).find(node => node.textContent === 'Refresh candidates').send('click');
  const button = walk(panel.element).find(node => node.textContent === 'Delete archived check-results');
  assert.equal(button.disabled, true);
  await button.send('click'); assert.equal(calls.length, 0);
  const confirm = field(panel, 'Confirm deletion of check-results');
  confirm.checked = true; await confirm.send('change');
  assert.equal(button.disabled, false);
  await button.send('click');
  assert.deepEqual(calls, [{ action: 'delete_skill_candidate', capsule_id: 'rocko',
    package_id: row.package_id, expected_package_sha256: row.package_sha256 }]);
  assert.match(panel.element.textContent, /0 retained/);
});

test('a deletion observed during inspection displays an honest disposition', async () => {
  const client = new GovernanceClient({ invoke: async path => {
    const query = new URL(path, 'http://localhost').searchParams;
    return { candidates: [], deleted: true, cleanup_complete: true,
      package_id: query.get('package_id'), package_sha256: 'b'.repeat(64) };
  } });
  assert.equal((await client.skillCandidates('rocko', { packageId: 'proposal' })).deleted, true);
});
