import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class MediaSearchEscapeTests(unittest.TestCase):
    def test_actual_search_callbacks(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        script = "const uiUrl = " + json.dumps(ui.as_uri() + "/") + ";\n" + r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
const {commitMediaSearchQuery} = await import(
  new URL('media-library-view-model.js', uiUrl).href
);
const app = readFileSync(new URL('app.js', uiUrl), 'utf8');
const libraryStart = app.indexOf('function renderMediaLibrary(');
assert.ok(libraryStart >= 0);
const start = app.indexOf('    const commitSearch = () => {', libraryStart);
const keydown = app.indexOf('    search.addEventListener("keydown", (event) => {', start);
const end = app.indexOf('    });', keydown);
assert.ok(start > libraryStart && keydown > start && end > keydown);
const callbacks = app.slice(start, end + '    });'.length);

function setup(query, input = query) {
  const media = {query, family: 'audio', pageIndex: 3, layout: 'list',
    tag: 'keep-tag', collection: 'keep-collection', pinFilter: 'pinned',
    selectedArtifactId: 'keep-artifact', selected: new Set(['keep-selection'])};
  const before = {...media};
  const pageState = {status: 'ready', pageIndex: 4, section: {artifacts: ['item']}};
  const batchState = {selected: new Set(['item'])};
  const section = pageState.section;
  const selection = batchState.selected;
  const events = {};
  const effects = [];
  const forbidden = [];
  const search = {value: input, addEventListener(name, handler) {
    assert.equal(events[name], undefined);
    events[name] = handler;
  }};
  const effect = name => () => forbidden.push(name);
  runInNewContext(callbacks, {search, uiState: {media}, filterDraft: {query}, pageState, batchState,
    commitMediaSearchQuery, restartFilteredPage: () => effects.push('search'),
    openId: {addEventListener() {}}, clearPageFilters: {},
    exactIdentity: () => null, openIdentity: effect('navigate'),
    stopPreview: () => effects.push('stop'),
    draw: () => effects.push('draw'), fetch: effect('fetch'),
    readPage: effect('readPage'), toast: effect('toast'), showToast: effect('toast'),
    persistUiState: effect('persist'), saveUiState: effect('persist'),
    localStorage: {setItem: effect('persist')},
    setTimeout: effect('timer'), setInterval: effect('timer')}, {timeout: 1000});
  assert.equal(events.change, undefined);
  assert.equal(typeof events.keydown, 'function');
  return {search, events, effects,
    key(key) {
      let prevented = 0;
      events.keydown({key, preventDefault() {prevented++;}});
      return prevented;
    },
    check(expectedQuery, expectedEffects) {
      assert.deepEqual(media, {...before, query: expectedQuery});
      assert.equal(media.selected, before.selected);
      assert.equal(pageState.pageIndex, 4);
      assert.equal(pageState.status, 'ready');
      assert.equal(pageState.section, section);
      assert.deepEqual(section, {artifacts: ['item']});
      assert.equal(batchState.selected, selection);
      assert.deepEqual([...selection], ['item']);
      assert.deepEqual(effects, expectedEffects);
      assert.deepEqual(forbidden, []);
    }
  };
}

// Escape consumes the browser default and commits only a changed query.
for (const [query, input] of [
  ['needle', 'needle'], ['needle', 'uncommitted'], ['needle', ''],
  [' ', ' '], ['', 'uncommitted'], ['', '']
]) {
  const h = setup(query, input);
  assert.equal(h.key('Escape'), 1);
  assert.equal(h.search.value, '');
  const effects = query === '' ? [] : ['search'];
  h.check('', effects);
  // A browser change delivered after Escape must be a no-op.
  h.events.change?.();
  h.check('', effects);
  assert.equal(h.key('Escape'), 1);
  h.check('', effects);
}

// Only Enter commits; input/blur never sends a request.
for (const action of ['Enter']) {
  for (const [query, input] of [
    ['old', 'new'], ['', 'new'], ['old', ''], ['same', 'same'], ['', '']
  ]) {
    const h = setup(query, input);
    if (action === 'Enter') assert.equal(h.key('Enter'), 1);
    else h.events.change?.();
    const effects = query === input ? [] : ['search'];
    assert.equal(h.search.value, input);
    h.check(input, effects);
    h.events.change?.();
    assert.equal(h.key('Enter'), 1);
    h.check(input, effects);
  }
}

for (const key of ['a', 'Tab', 'ArrowDown', 'Backspace']) {
  const h = setup('committed', 'uncommitted');
  assert.equal(h.key(key), 0);
  assert.equal(h.search.value, 'uncommitted');
  h.check('committed', []);
}
'''
        result = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
