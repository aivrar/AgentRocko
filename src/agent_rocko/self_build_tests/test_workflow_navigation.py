import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class WorkflowNavigationTests(unittest.TestCase):
    def test_exact_navigation_recent_views_and_guards(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        script = "const uiUrl = " + json.dumps(ui.as_uri() + "/") + ";\n" + r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
// Execute the entire panel with a small DOM and mocked service boundaries.
class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.listeners = {};
    this.attributes = {}; this.style = {}; this._text = ''; this._value = '';
    this.disabled = false; this.hidden = false; this.open = false;
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(x => x.textContent).join(''); }
  set innerHTML(value) { throw new Error('IDs must be rendered as text'); }
  append(...items) {
    for (const item of items) {
      if (item.parentElement) {
        item.parentElement.children = item.parentElement.children.filter(x => x !== item);
      }
      item.parentElement = this; this.children.push(item);
    }
  }
  replaceChildren(...items) {
    for (const item of this.children) item.parentElement = null;
    this.children = []; this._text = ''; this.append(...items);
  }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  removeAttribute(key) { delete this.attributes[key]; }
  addEventListener(name, fn) { (this.listeners[name] ??= []).push(fn); }
  emit(name) { for (const fn of this.listeners[name] ?? []) fn({preventDefault() {}}); }
  focus() { this.focused = true; }
  get options() { return this.children.filter(x => x.tagName === 'OPTION'); }
  get value() { return this._value || (this.tagName === 'SELECT' ? this.options[0]?.value ?? '' : ''); }
  set value(value) { this._value = String(value); }
  checkValidity() { return true; }
}
const document = {
  visibilityState: 'visible', listeners: {}, createElement: tag => new Element(tag),
  addEventListener(name, fn) { this.listeners[name] = fn; },
  removeEventListener(name) { delete this.listeners[name]; }
};
const schedulerCalls = [];
class RecursivePollScheduler {
  start() { schedulerCalls.push('start'); }
  resume() { schedulerCalls.push('resume'); }
  suspend() {}
  dispose() {}
}
const source = readFileSync(new URL('orchestration-workflow-panel.js', uiUrl), 'utf8');
const factory = runInNewContext(source.replace(/^import .*;\r?\n/gm, '')
  .replace('export function createWorkflowPanel', 'function createWorkflowPanel')
  + '\ncreateWorkflowPanel;', {
  document, AbortController, RecursivePollScheduler,
  subscribeWorkflowChanges: () => () => {},
  createSkillCandidatePanel: () => ({element: new Element('section'), update() {}, suspend() {}, dispose() {}}),
  createWorkflowRecoveryControls: () => ({root: new Element('fieldset'), value() {}, load() {}, lock() {}, restore() {}, exportDraft: () => null}),
  workloadEditor: () => ({root: new Element('div'), value: () => [], updateScope() {}, loadWorkloads() {}, exportDraft: () => []}),
  parseReviewCandidateIds: () => [], validateWorkflowMessageTrigger: value => value,
  workflowDisplayName: row => row.workflow_id,
  jobReportLines: () => [], HARNESS_LIMIT_EXPLANATIONS: {}  // 11-18: the panel's saved-chat-activity.js imports (Source323a A5)
}, {timeout: 1000});
const walk = root => [root, ...root.children.flatMap(walk)];
const findButton = (root, title) => walk(root).find(x => x.tagName === 'BUTTON' && x.textContent === title);
const tick = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };
const result = id => ({workflow: {
  schema_version: 1, owner_capsule_id: 'owner', workflow_id: id, has_run_request: false,
  status: 'paused', desired_control: 'paused', resource_status: 'clear', rounds: [], policy: {},
  outputs: {}, suggested_tasks: [], task_list: null
}, dispatch: {active: false}});
const reads = [], lists = [], selections = [], mutations = [];
let readHandler = async id => result(id), rejectMutation;
const client = {
  async listWorkflows(owner, options) {
    lists.push({owner, ...options});
    return {workflows: [{workflow_id: options.cursor ? 'page-two' : 'page-one'}],
      hasMore: !options.cursor, nextCursor: 'cursor-two', incomplete: false};
  },
  async readWorkflow(owner, id, options) {
    reads.push({owner, id, ...options}); return readHandler(id);
  }
};
const makePanel = () => factory({orchestratorClient: client,
  governanceClient: {manageOrchestrator(payload) {
    mutations.push(payload); return new Promise((resolve, reject) => { rejectMutation = reject; });
  }}, projection: {capsule: {capsule_id: 'owner'}}, graph: {capsules: []},
  makeIdentity: kind => kind + '-id', onSelectionChange: id => selections.push(id)});
const panel = makePanel(), root = panel.element;
const open = findButton(root, 'Open');
assert.ok(open, 'The panel provides direct Open');
assert.equal(open.type, 'submit', 'A native submit button allows Enter from the ID input');
const directForm = open.parentElement;
assert.equal(directForm.tagName, 'FORM');
const draft = walk(directForm).find(x => x.tagName === 'INPUT');
assert.equal(draft.attributes['aria-label'], 'Workflow ID');
assert.equal(draft.maxLength, 128);
const recentSection = () => walk(root).find(x => x.children[0]?.textContent === 'Recent views');
const recentButtons = () => walk(recentSection()).filter(x => x.tagName === 'BUTTON');
const recentIds = () => recentButtons().map(x => x.textContent);
const submit = async id => { draft.value = id; directForm.emit('submit'); await tick(); };
const errors = () => walk(root).filter(x => x.attributes.role === 'alert').map(x => x.textContent).join(' ');
await panel.refresh();
findButton(root, 'Next page').emit('click'); await tick();
assert.equal(lists.at(-1).cursor, 'cursor-two');
const listCount = lists.length;
await submit('known:workflow-409');
assert.equal(reads.at(-1).owner, 'owner');
assert.equal(reads.at(-1).id, 'known:workflow-409');
assert.ok(reads.at(-1).signal instanceof AbortSignal);
assert.equal(selections.at(-1), 'known:workflow-409');
assert.deepEqual(recentIds(), ['known:workflow-409']);
assert.equal(lists.length, listCount, 'Direct navigation must not scan directory pages');
assert.ok(walk(root).some(x => x.textContent === 'Page 2 · 1 workflow'));
draft.value = 'unfinished.draft';
await panel.refresh();
assert.equal(draft.value, 'unfinished.draft');
assert.equal(lists.at(-1).cursor, 'cursor-two', 'Status refresh preserves the page cursor');
assert.deepEqual(recentIds(), ['known:workflow-409']);
const readCount = reads.length, selectionCount = selections.length;
for (const invalid of ['', 'bad/id', '<script>', 'a'.repeat(129), ' leading']) {
  await submit(invalid);
  assert.equal(reads.length, readCount); assert.equal(selections.length, selectionCount);
  assert.match(errors(), /ASCII/); assert.equal(draft.attributes['aria-invalid'], 'true');
}
readHandler = async () => { throw new Error('Exact workflow missing'); };
await submit('missing');
assert.match(errors(), /Exact workflow missing/);
assert.deepEqual(recentIds(), ['known:workflow-409']);
readHandler = async id => ({...result(id), workflow: {...result(id).workflow, owner_capsule_id: 'other'}});
await submit('wrong-owner');
assert.match(errors(), /did not match/);
assert.deepEqual(recentIds(), ['known:workflow-409']);
readHandler = async id => result('wrong-id');
await submit('mismatched');
assert.match(errors(), /did not match/);
assert.deepEqual(recentIds(), ['known:workflow-409']);
let resolveSlow;
readHandler = id => id === 'slow' ? new Promise(resolve => { resolveSlow = resolve; }) : Promise.resolve(result(id));
draft.value = 'slow'; directForm.emit('submit'); await tick();
const staleSignal = reads.at(-1).signal;
draft.value = 'newer'; directForm.emit('submit'); await tick();
assert.equal(staleSignal.aborted, true);
resolveSlow(result('slow')); await tick();
assert.equal(reads.at(-1).id, 'newer');
assert.equal(recentIds()[0], 'newer'); assert.equal(recentIds().includes('slow'), false);
readHandler = async id => result(id);
for (let i = 0; i < 10; i++) await submit('recent-' + i);
assert.deepEqual(recentIds(), ['recent-9', 'recent-8', 'recent-7', 'recent-6', 'recent-5', 'recent-4', 'recent-3', 'recent-2']);
const recentTarget = recentButtons().find(x => x.textContent === 'recent-4');
draft.value = 'retained draft'; recentTarget.emit('click'); await tick();
assert.equal(reads.at(-1).id, 'recent-4'); assert.equal(reads.at(-1).owner, 'owner');
assert.equal(recentIds()[0], 'recent-4'); assert.equal(recentIds().length, 8);
assert.equal(new Set(recentIds()).size, 8); assert.equal(draft.value, 'retained draft');
assert.equal(mutations.length, 0, 'Opening workflows has no mutation authority');
findButton(root, 'View').emit('click'); await tick();
assert.equal(recentIds()[0], reads.at(-1).id, 'Directory View shares successful-view tracking');
assert.equal(lists.length, listCount + 1);
const retainedControls = recentButtons();
await panel.refresh(); await tick();
assert.equal(recentButtons().length, retainedControls.length);
for (const [index, control] of retainedControls.entries()) {
  assert.equal(recentButtons()[index], control, 'Status refresh must preserve controls and keyboard focus');
}
// Programmatic event delivery intentionally bypasses disabled DOM controls to test guards too.
assert.equal(errors().trim(), '', 'Successful workflow reads must render without a dependency error');
findButton(root, 'Cancel').emit('click'); await tick();
assert.equal(mutations.length, 1);
const blockedReads = reads.length, blockedSelections = selections.length;
assert.equal(open.disabled, true); assert.equal(draft.disabled, true);
assert.ok(recentButtons().every(x => x.disabled));
await submit('blocked-while-sending'); recentTarget.emit('click'); await tick();
assert.equal(reads.length, blockedReads); assert.equal(selections.length, blockedSelections);
rejectMutation(new Error('Unconfirmed mutation')); await tick();
assert.equal(open.disabled, true, 'An unconfirmed pending mutation still blocks selection');
await submit('blocked-while-pending'); recentButtons()[0].emit('click'); await tick();
assert.equal(reads.length, blockedReads); assert.equal(mutations.length, 1);
findButton(root, 'Set aside request').emit('click'); await tick();
assert.equal(open.disabled, false);
panel.suspend();
await submit('suspended'); recentButtons()[0].emit('click'); await tick();
assert.equal(reads.length, blockedReads);
panel.resume(); await tick();
document.visibilityState = 'hidden'; document.listeners.visibilitychange();
const hiddenReads = reads.length;
await submit('hidden'); recentButtons()[0].emit('click'); await tick();
assert.equal(reads.length, hiddenReads);
document.visibilityState = 'visible'; document.listeners.visibilitychange(); await tick();
let resolveDisposed;
readHandler = id => new Promise(resolve => { resolveDisposed = () => resolve(result(id)); });
draft.value = 'disposed-flight'; directForm.emit('submit'); await tick();
const beforeDispose = recentIds();
panel.dispose();
assert.equal(reads.at(-1).signal.aborted, true);
resolveDisposed(); await tick();
assert.deepEqual(recentIds(), beforeDispose);
const disposedReads = reads.length;
await submit('disposed'); recentButtons()[0].emit('click'); await tick();
assert.equal(reads.length, disposedReads);
assert.throws(() => panel.updateContext({capsule: {capsule_id: 'other'}}, {}), /another owner/);
const fresh = makePanel();
const freshRecent = walk(fresh.element).find(x => x.children[0]?.textContent === 'Recent views');
assert.equal(freshRecent.hidden, true, 'Recent views are limited to this panel lifetime');
fresh.dispose();
assert.equal(schedulerCalls.length, 0, 'Navigation must not introduce polling');
'''
        result = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
