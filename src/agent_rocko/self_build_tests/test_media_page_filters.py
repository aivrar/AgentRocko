import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class MediaPageFiltersTests(unittest.TestCase):
    def test_page_filter_transitions_and_toolbar(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        script = "const uiUrl = " + json.dumps(ui.as_uri() + "/") + ";\n" + r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
const {clearMediaPageFilters, commitMediaSearchQuery} = await import(
  new URL('media-library-view-model.js', uiUrl).href
);
const app = readFileSync(new URL('app.js', uiUrl), 'utf8');
const libraryStart = app.indexOf('function renderMediaLibrary(');
assert.ok(libraryStart >= 0);
const toolbarStart = app.indexOf('    const toolbar = element("section", "panel media-toolbar");', libraryStart);
const toolbarEnd = app.indexOf('    const organizationFilters = ', toolbarStart);
assert.ok(toolbarStart > libraryStart && toolbarEnd > toolbarStart);
const toolbarSource = app.slice(toolbarStart, toolbarEnd);
// Render the help from the candidate source, including the live batch limit.
const copyElement = (tag, className = '', text = '') => ({tag, className, text,
  children: [], append(...children) {this.children.push(...children);}});
const copyStart = app.indexOf('    const organizationCopy = ', toolbarEnd);
const copyEnd = app.indexOf('    const tagField = ', copyStart);
assert.ok(copyStart > toolbarEnd && copyEnd > copyStart);
const copy = runInNewContext('(() => {' + app.slice(copyStart, copyEnd) +
  '\nreturn organizationCopy;})()', {element: copyElement}, {timeout: 1000});
assert.ok(copy.children.some(node => node.tag === 'small' &&
  /whole saved library/.test(node.text) && /temporary worker files are not included/.test(node.text)));
const batchHelpStart = app.indexOf('      batchBody.append(element(', copyEnd);
const batchHelpEnd = app.indexOf('\n', batchHelpStart);
assert.ok(batchHelpStart > copyEnd && batchHelpEnd > batchHelpStart);
for (const maximumCurationBatch of [1, 37]) {
  const batchBody = copyElement('div');
  runInNewContext(app.slice(batchHelpStart, batchHelpEnd),
    {element: copyElement, batchBody, ARTIFACT_CLIENT_LIMITS: {maximumCurationBatch}},
    {timeout: 1000});
  assert.equal(batchBody.children[0].text,
    `Replace your tags, collections, notes, and pin settings on up to ${maximumCurationBatch} selected artifacts. Review checks current revisions without saving changes.`);
}
const makeState = (query, family) => ({query, family, tag: 'keep-tag',
  collection: 'keep-collection', pinFilter: 'pinned', layout: 'list',
  selectedArtifactId: 'keep-artifact', pageIndex: 3,
  selected: new Set(['keep-selection'])});
for (const [query, family, changed] of [
  ['needle', 'all', true], ['', 'image', true], ['needle', 'audio', true],
  ['', 'all', false], [' ', 'all', true]
]) {
  const media = makeState(query, family);
  const before = {...media};
  assert.equal(clearMediaPageFilters(media), changed);
  assert.deepEqual(media, {...before, query: '', family: 'all'});
  assert.equal(media.selected, before.selected);
  assert.equal(clearMediaPageFilters(media), false);
}
for (const [query, family, changed] of [
  ['needle', 'all', true], ['', 'image', true], ['needle', 'audio', true],
  ['', 'all', false]
]) {
  const media = makeState(query, family);
  const before = {...media};
  const pageState = {status: 'ready', pageIndex: 4, section: {artifacts: ['item']}};
  const batchState = {selected: new Set(['item'])};
  const originalPage = pageState.section;
  const originalSelection = batchState.selected;
  let active = null;
  let redraws = 0;
  let stops = 0;
  let rendered;
  let restoredKey;
  const effects = [];
  function element(tag, className = '', text = '') {
    return {tag, className, text, dataset: {}, children: [], events: {},
      attributes: {}, disabled: false,
      append(...children) {this.children.push(...children);},
      setAttribute(key, value) {this.attributes[key] = value;},
      addEventListener(key, handler) {this.events[key] = handler;},
      focus() {active = this;}
    };
  }
  function flatten(node) {return [node, ...node.children.flatMap(flatten)];}
  const effect = name => () => {effects.push(name);};
  const context = {element, uiState: {media}, filterDraft: {query}, pageState, batchState,
    clearMediaPageFilters, commitMediaSearchQuery,
    NAV_ARTIFACT_ID: /^sha256:[0-9a-f]{64}$/,
    restartFilteredPage() {effects.push('search'); context.draw();},
    currentWorkspaceFocusKey: () => active?.dataset.focusKey || null,
    stopPreview: () => {stops++;},
    readPage: effect('fetch'), fetch: effect('fetch'),
    persistUiState: effect('persist'), saveUiState: effect('persist'),
    localStorage: {setItem: effect('persist')},
    toast: effect('toast'), showToast: effect('toast'),
    setTimeout: effect('timer'), setInterval: effect('timer'),
    draw() {
      redraws++;
      restoredKey = context.currentWorkspaceFocusKey();
      render();
      const replacement = flatten(rendered).find(node => node.dataset.focusKey === restoredKey);
      if (replacement && !replacement.disabled) replacement.focus();
    }
  };
  function render() {
    // Each redraw gets a function scope even though the VM context is reused.
    // Top-level const declarations must not collide on the second render.
    rendered = runInNewContext('(() => {\n' + toolbarSource + '\nreturn toolbar;\n})()', context,
      {timeout: 1000});
  }
  render();
  let nodes = flatten(rendered);
  let clear = nodes.find(node => node.text === 'Clear search');
  assert.ok(clear);
  assert.equal(clear.tag, 'button');
  assert.equal(clear.type, 'button');
  assert.equal(clear.disabled, !changed);
  assert.equal(clear.dataset.focusKey, 'media.filter.clear');
  assert.ok(nodes.some(node => node.text === 'Search library'));
  assert.ok(nodes.some(node => node.tag === 'option' && node.value === 'all' && node.text === 'All types'));
  clear.focus();
  clear.events.click();
  assert.equal(redraws, changed ? 1 : 0);
  assert.deepEqual(media, {...before, query: '', family: 'all'});
  assert.equal(media.selected, before.selected);
  assert.equal(pageState.pageIndex, 4);
  assert.equal(pageState.section, originalPage);
  assert.equal(batchState.selected, originalSelection);
  assert.deepEqual([...batchState.selected], ['item']);
  assert.deepEqual(effects, changed ? ['search'] : []);
  if (changed) {
    assert.equal(restoredKey, 'media.filter.query');
    assert.equal(active.dataset.focusKey, 'media.filter.query');
    assert.equal(active.value, '');
  }
  nodes = flatten(rendered);
  clear = nodes.find(node => node.text === 'Clear search');
  assert.equal(clear.disabled, true);
  clear.events.click();
  assert.equal(redraws, changed ? 1 : 0);
  const search = nodes.find(node => node.dataset.focusKey === 'media.filter.query');
  const previousRedraws = redraws;
  const previousStops = stops;
  search.events.change?.();
  let prevented = 0;
  search.events.keydown({key: 'Enter', preventDefault() {prevented++;}});
  assert.equal(prevented, 1);
  assert.equal(redraws, previousRedraws);
  assert.equal(stops, previousStops);
  search.value = 'new query';
  search.events.input();
  assert.equal(media.query, '');
  assert.equal(redraws, previousRedraws);
  assert.equal(search.events.change, undefined);
  search.events.keydown({key: 'Enter', preventDefault() {}});
  assert.equal(media.query, 'new query');
  assert.equal(redraws, previousRedraws + 1);
  assert.equal(stops, previousStops);
  assert.deepEqual(effects, changed ? ['search', 'search'] : ['search']);
}
'''
        result = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
