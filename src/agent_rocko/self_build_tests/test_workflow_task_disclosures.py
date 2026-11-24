import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class WorkflowTaskDisclosuresTests(unittest.TestCase):
    def test_task_disclosures_and_retention(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        script = "const uiUrl = " + json.dumps(ui.as_uri() + "/") + ";\n" + r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
const source = readFileSync(new URL('orchestration-workflow-panel.js', uiUrl), 'utf8');
const start = source.indexOf('  function captureEvidence() {');
const end = source.indexOf('  async function readSelected(', start);
assert.ok(start >= 0 && end > start);
// Execute the candidate's evidence renderer and real workflow selection lifecycle.
// This minimal DOM rejects HTML insertion and preserves exact textContent.
class Element {
  constructor(tag) {this.tag = tag; this.children = []; this.open = false; this._text = '';}
  set textContent(value) {this._text = String(value); this.children = [];}
  get textContent() {return this._text + this.children.map(child => child.textContent).join('');}
  set innerHTML(value) {throw new Error('Prompts must never be inserted as HTML');}
  insertAdjacentHTML() {throw new Error('Prompts must never be inserted as HTML');}
  append(...children) {this.children.push(...children);}
  replaceChildren(...children) {this._text = ''; this.children = children;}
  addEventListener() {}
}
const document = {createElement: tag => new Element(tag)};
const nodeStart = source.indexOf('  const node = ');
const nodeEnd = source.indexOf('  const element = ', nodeStart);
assert.ok(nodeStart >= 0 && nodeEnd > nodeStart);
const api = runInNewContext(`(() => {
${source.slice(nodeStart, nodeEnd)}
const evidence = node('div'), evidenceStates = new Map(), taskDisclosures = new Map();
let selected = 'first', data = null, readVersion = 0, readController = null;
let reading = false, buildPermissionState = null;
const buildPermission = {}, candidateLimit = {}, qualifySaved = {}, savedReviewIds = {};
const readError = {}, picker = {}, choiceNotice = {};
const syncPoll = () => {}, draw = () => {}, onSelectionChange = () => {}, onInspect = () => {};
const label = value => ({active: 'Running', completed: 'Complete'}[value] || value);
${source.slice(start, end)}
return {
  render(workflow) {data = {workflow}; drawEvidence();},
  select: selectWorkflow,
  evidence,
  states: evidenceStates
};
})()`, {document}, {timeout: 1000});
const task = (id, prompt = 'Same instructions', status = 'active', depends = []) =>
  ({workload_id: id, prompt, status, role: 'worker', depends_on: depends});
const workflow = tasks => ({rounds: [], outputs: {}, suggested_tasks: [], task_list: tasks});
const taskList = () => api.evidence.children.find(child => child.children[0]?.textContent === 'Task list');
const rows = () => taskList().children.slice(1);
const disclosure = row => row.children.find(child => child.tag === 'details');
const full = row => disclosure(row)?.children.find(child => child.tag === 'pre');
const markup = '<img src=x onerror="throw 1">\n  <script>alert(1)</script> & 😀\n';
let tasks = [task('a', markup), task('b', 'Same instructions', 'completed', ['a'])];
api.render(workflow(tasks));
assert.equal(taskList().open, false);
assert.equal(rows().length, 2);
for (const row of rows()) {
  assert.ok(disclosure(row), 'Each task needs a native disclosure');
  assert.equal(disclosure(row).open, false);
  assert.equal(disclosure(row).children[0].tag, 'summary');
  assert.equal(disclosure(row).children[0].textContent, 'Full instructions');
}
assert.equal(full(rows()[0]).textContent, markup);
assert.equal(full(rows()[0]).children.length, 0);
assert.equal(rows()[0].children[1].textContent, markup.replace(/\s+/gu, ' ').trim());
assert.match(rows()[0].children[0].textContent, /a · worker · Running/);
assert.match(rows()[1].children[0].textContent, /b · worker · Complete · Depends on: a/);
// Outer disclosure state survives alongside independent nested task state.
api.evidence.children[0].open = true;
taskList().open = true;
disclosure(rows()[0]).open = true;
tasks = [task('b'), task('a', markup, 'completed'), task('c')];
api.render(workflow(tasks));
assert.equal(api.evidence.children[0].open, true);
assert.equal(taskList().open, true);
assert.deepEqual(rows().map(row => disclosure(row).open), [false, true, false]);
assert.match(rows()[1].children[0].textContent, /Complete/);
assert.equal(full(rows()[1]).textContent, markup);
// Same workload IDs in a different workflow cannot inherit opened state.
api.select('second');
api.render(workflow([task('a'), task('b')]));
assert.deepEqual(rows().map(row => disclosure(row).open), [false, false]);
disclosure(rows()[1]).open = true;
api.select('first');
api.render(workflow(tasks));
assert.deepEqual(rows().map(row => disclosure(row).open), [false, true, false]);
assert.equal(taskList().open, true);
disclosure(rows()[1]).open = false;
api.render(workflow(tasks));
assert.equal(disclosure(rows()[1]).open, false);
api.select('second');
api.render(workflow([task('a'), task('b')]));
assert.deepEqual(rows().map(row => disclosure(row).open), [false, true]);
// Include astral characters at the truncation boundary, empty text and whitespace.
for (const prompt of ['', 'short', '😀'.repeat(160), '😀'.repeat(161),
                      'x'.repeat(158) + '😀😀tail', 'a\n\t b', markup.repeat(8)]) {
  api.render(workflow([task('unicode', prompt)]));
  const row = rows()[0];
  const preview = row.children[1].textContent;
  const normalized = Array.from(prompt.replace(/\s+/gu, ' ').trim());
  assert.ok(Array.from(preview).length <= 160);
  assert.equal(preview, normalized.length > 160
    ? normalized.slice(0, 159).join('') + '…' : normalized.join(''));
  assert.equal(full(row).textContent, prompt);
  assert.equal(full(row).children.length, 0);
}
// Retained state is capped in both dimensions even with many opened tasks.
api.select('many');
const many = Array.from({length: 300}, (_, index) => task('task-' + index));
api.render(workflow(many));
for (const row of rows()) disclosure(row).open = true;
api.render(workflow(many));
assert.equal(rows().filter(row => disclosure(row).open).length, 256);
for (let index = 0; index < 20; index++) {
  api.select('workflow-' + index);
  api.render(workflow([task('shared')]));
  disclosure(rows()[0]).open = true;
}
api.select('latest');
assert.equal(api.states.size, 16);
assert.equal(api.states.has('many'), false);
api.select('workflow-19');
api.render(workflow([task('shared')]));
assert.equal(disclosure(rows()[0]).open, true);
api.select('workflow-0');
api.render(workflow([task('shared')]));
assert.equal(disclosure(rows()[0]).open, false);
api.render(workflow(null));
assert.equal(taskList(), undefined);
api.render(workflow([]));
assert.equal(rows().length, 0);
'''
        result = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
