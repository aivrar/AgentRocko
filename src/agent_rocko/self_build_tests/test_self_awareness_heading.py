import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class SelfAwarenessHeadingTests(unittest.TestCase):
    def test_rendered_self_awareness_heading(self):
        source_path = Path(__file__).resolve().parents[1] / "ui" / "governance-workspaces.js"
        script = "const sourceUrl = " + json.dumps(source_path.as_uri()) + ";\n" + r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = {};
    this.style = {};
    this.value = '';
    this._text = '';
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  append(...items) { this.children.push(...items); }
  insertBefore(item, reference) {
    const position = this.children.indexOf(reference);
    assert.notEqual(position, -1);
    this.children.splice(position, 0, item);
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener() {}
}

const source = readFileSync(new URL(sourceUrl), 'utf8');
const build = runInNewContext(
  source.replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '')
    + '\nbuildSelfAwarenessWorkbench;',
  {document: {createElement: tag => new Element(tag)}, TextEncoder},
  {timeout: 1000}
);
const walk = root => [root, ...root.children.flatMap(walk)];
for (const model of [{}, {identity: {build_id: 'heading-regression'},
    durable_state: {application_services: {domains: [{domain_id: 'test', capability_count: 1}]}}}]) {
  const root = build({
    governanceClient: {}, initialSelfModel: model,
    initialImplementationStatus: {ok: true, generation: 1},
    initialSelfBuildStatus: {available: true},
    makeIdentity: () => 'heading-regression'
  });
  const awareness = root.children[0];
  assert.equal(awareness.tagName, 'SECTION');
  assert.equal(awareness.children[0].textContent, 'ABOUT ROCKO');
  const headings = walk(awareness).filter(node => node.tagName === 'H3');
  assert.equal(headings.length, 1);
  assert.equal(headings[0].textContent, 'What Rocko knows about itself');
  assert.equal(walk(root).some(node => node.tagName === 'H3'
    && node.textContent === 'What Agent Rocko knows about itself'), false);
}
'''
        result = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
