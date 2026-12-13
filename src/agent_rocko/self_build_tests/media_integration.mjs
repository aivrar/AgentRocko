// Exercise the complete gallery renderer with controlled asynchronous transports.
// The small DOM fixture implements only the standard methods this renderer uses.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

export async function runMediaRegressions(uiUrl, fixtures) {
  const helpers = await import(new URL('media-library-view-model.js', uiUrl));
  const storagePanels = await import(new URL('host-storage-panel.js', uiUrl));
  const presentation = await import(new URL('ui-presentation.js', uiUrl));
  const {createMediaSourceFields} = await import(new URL('media-library-controls.js', uiUrl));
  const {createHostedMediaPanel} = await import(new URL('hosted-media-panel.js', uiUrl));
  const {ArtifactClient, ARTIFACT_CLIENT_LIMITS, artifactBareMediaType, artifactMediaFamily} = await import(new URL('artifact-client.js', uiUrl));
  const unicode = await import(new URL('curation-unicode.js', uiUrl));
  if (fixtures.unicode_version === unicode.CURATION_UNICODE_VERSION) {
    assert.equal(unicode.CURATION_UNICODE_VERSION, fixtures.unicode_version);
  } else {
    assert.equal(unicode.CURATION_UNICODE_VERSION, '16.0.0');
  }
  for (const [input, expected] of fixtures.casefold) assert.equal(unicode.curationCasefold(input), expected);
  for (const input of fixtures.whitespace) assert.equal(unicode.stripCurationWhitespace(input + 'tag' + input), 'tag');
  for (const row of fixtures.previews) {
    const current = row.preview.items[0].current;
    const client = new ArtifactClient({invoke: async () => row.preview});
    const result = await client.previewCuration({items: [{artifactId: current.artifact_id,
      expectedRevision: current.revision, expectedChangeToken: current.change_token,
      desired: {tags: row.input, collections: [], notes: '', pinned: false}}]});
    assert.deepEqual(result.items[0].desired.tags, row.expected);
  }
  for (const row of fixtures.curation_pages) {
    const client = new ArtifactClient({invoke: async () => row.page});
    const page = await client.readCurationPage({tag: row.query, collection: row.query});
    assert.equal(page.entries.length, 1, 'Accept the backend Unicode-filtered page');
    await assert.rejects(client.readCurationPage({tag: 'unrelated'}), /tag filter/);
    await assert.rejects(client.readCurationPage({collection: 'unrelated'}), /collection filter/);
  }

  const app = readFileSync(new URL('app.js', uiUrl), 'utf8');
  const source = app.slice(app.indexOf('const MEDIA_PAGE_LIMIT ='), app.indexOf('function mediaPlayerKind('));
  const flush = () => new Promise(resolve => setImmediate(resolve));
  function setup() {
    const document = {activeElement: null};
    class Node {
      constructor(tag, className = '', text = '') {
        Object.assign(this, {tag, className, text, children: [], parent: null, dataset: {}, attributes: {},
          events: {}, disabled: false, value: '', open: false, checked: false, scrollTop: 0});
        if (['input', 'textarea'].includes(tag)) {this.selectionStart = 0; this.selectionEnd = 0; this.selectionDirection = 'none';}
      }
      get textContent() {return this.text + this.children.map(n => n.textContent).join('');}
      get firstChild() {return this.children[0] || null;}
      set textContent(value) {this.text = value; this.children = [];}
      get isConnected() {return this === root || Boolean(this.parent?.isConnected);}
      append(...nodes) {for (let node of nodes) {if (typeof node === 'string') node = new Node('text', '', node); node.parent = this; this.children.push(node);}}
      replaceChildren(...nodes) {this.children.forEach(n => n.parent = null); this.children = []; this.append(...nodes);}
      replaceWith(node) {const parent = this.parent; if (parent) {parent.children[parent.children.indexOf(this)] = node; node.parent = parent; this.parent = null;}}
      setAttribute(key, value) {this.attributes[key] = String(value);}
      removeAttribute(key) {delete this.attributes[key];}
      addEventListener(key, callback) {(this.events[key] ??= []).push(callback);}
      fire(key) {if (key === 'click' && this.disabled) throw Error('Clicked disabled button: ' + this.textContent); for (const fn of this.events[key] || []) fn({key, preventDefault() {}});}
      focus() {document.activeElement = this;}
      setSelectionRange(start, end, direction) {Object.assign(this, {selectionStart: start, selectionEnd: end, selectionDirection: direction});}
      querySelectorAll(selector) {
        const key = {'[data-media-batch-progress]': 'mediaBatchProgress', '[data-media-scroll-key]': 'mediaScrollKey'}[selector];
        assert.ok(key, 'Add the requested standard selector to the fixture: ' + selector);
        return all(this).filter(n => n !== this && key in n.dataset);
      }
      querySelector(selector) {return this.querySelectorAll(selector)[0] || null;}
      matches(selector) {return selector === ':disabled' && this.disabled;}
    }
    class Media extends Node {pause() {} load() {}}
    class Image extends Node {}
    const all = node => [node, ...node.children.flatMap(all)];
    const root = new Node('main');
    const element = (tag, cls, text) => new (['audio','video'].includes(tag) ? Media : tag === 'img' ? Image : Node)(tag, cls, text);
    document.createTextNode = text => element('text', '', text);
    const manifest = id => ({artifact_id: 'sha256:' + id.repeat(64), sha256: id.repeat(64),
      media_type: 'text/plain', size_bytes: 10, producer: 'fixture', created_at_ns: 1,
      operation_id: null, job_id: null, parent_artifact_ids: [], provenance: {}, metadata: {}});
    const manifests = [manifest('1'), manifest('2')];
    const detail = id => ({manifest: manifests.find(m => m.artifact_id === id), curation: {
      artifact_id: id, revision: 0, change_token: 'a'.repeat(64), tags: ['Warm, cinematic'],
      collections: ['Film, 2026'], notes: '', pinned: false}});
    const section = {artifacts: manifests, hasMore: false, nextAfterArtifactId: null, artifactInventoryRevision: 1, curationRevision: 0};
    const client = {readMediaPage: async () => section, readDetail: async id => detail(id),
      readTextPreview: async () => ({text: 'fixture text', truncated: false}),
      previewCuration: async ({items}) => ({items: items.map(item => ({...item, would_change: true}))})};
    const uiState = {media: {query: '', family: 'all', tag: '', collection: '', pinFilter: 'any',
      layout: 'grid', selectedArtifactId: null, pageArtifactIds: []}};
    const key = value => all(root).find(n => n.dataset.focusKey === value);
    let command = 0;
    const context = {document, element, elements: {workspacePanel: root}, uiState,
      ...helpers, ...storagePanels, ...presentation, createHostedMediaPanel, createMediaSourceFields,
      createMediaThumbnails: () => ({observe() {}, reset() {}, dispose() {}}),
      applicationClient: {invoke: async () => {throw new Error('Unexpected service call');}},
      artifactClient: client, ARTIFACT_CLIENT_LIMITS, artifactBareMediaType, artifactMediaFamily,
      NAV_ARTIFACT_ID: /^sha256:[0-9a-f]{64}$/,
      AbortController, DOMException, HTMLMediaElement: Media, HTMLImageElement: Image,
      formatBytes: String, formatNanosecondTime: String, stateList: () => element('dl'),
      reportBrowserError: (where, error) => {throw error;}, recordFeedback() {}, navigate() {},
      browserCommandId: () => `command-${++command}`, navigator: {clipboard: {writeText: async () => {}}},
      currentWorkspaceFocusKey: () => document.activeElement?.dataset.focusKey || null,
      restoreWorkspaceFocus(id, selection) {const node = key(id); if (node) {node.focus(); if (selection) node.setSelectionRange(selection.start, selection.end, selection.direction);}}};
    const mount = runInNewContext(source + '\nrenderMediaLibrary();', context);
    const button = text => all(root).find(n => n.tag === 'button' && n.textContent === text);
    const field = (id, value) => {const node = key(id); assert.ok(node, id); node.value = value; node.fire('input'); return node;};
    return {root, all: () => all(root), key, field, button, mount, client, manifests, detail, section, uiState, document};
  }

  // An inventory redraw must preserve drafts, caret and disclosure state.
  {
    const h = setup(); await flush();
    const tag = h.field('media.filter.tag', 'unsaved'); tag.focus(); tag.setSelectionRange(2, 4, 'forward');
    h.field('media.filter.query', 'unfinished search');
    const batch = h.all().find(n => n.className === 'media-batch-panel'); batch.open = true; batch.fire('toggle');
    h.mount.onProductState({snapshot: {artifacts: {watermark: {revision: 2}}}});
    assert.equal(h.key('media.filter.tag').value, 'unsaved');
    assert.equal(h.key('media.filter.query').value, 'unfinished search');
    assert.equal(h.document.activeElement, h.key('media.filter.tag'));
    assert.equal(h.document.activeElement.selectionStart, 2);
    assert.equal(h.document.activeElement.selectionEnd, 4);
    assert.equal(h.uiState.media.tag, '');
    assert.equal(h.all().find(n => n.className === 'media-batch-panel').open, true);
    h.mount.dispose();
  }
  // A selection while Refresh is awaiting its response must not invalidate the page.
  {
    const h = setup(); await flush();
    let release;
    h.client.readMediaPage = () => new Promise(resolve => release = resolve);
    h.button('Refresh').fire('click');
    h.key('media.artifact.' + h.manifests[1].artifact_id).fire('click'); await flush();
    release(h.section); await flush();
    assert.notEqual(h.button('Refresh').attributes['aria-busy'], 'true');
    assert.equal(h.uiState.media.selectedArtifactId, h.manifests[1].artifact_id);
    assert.ok(h.button('Review changes'));
    h.mount.dispose();
  }
  // Text preview may complete before the selected detail; both must settle.
  {
    const h = setup(); await flush();
    let release;
    h.client.readDetail = () => new Promise(resolve => release = resolve);
    h.key('media.artifact.' + h.manifests[1].artifact_id).fire('click');
    h.button('Preview').fire('click'); await flush();
    release(h.detail(h.manifests[1].artifact_id)); await flush();
    assert.ok(h.button('Review changes'));
    assert.ok(h.all().some(n => n.className === 'media-text-preview' && n.textContent === 'fixture text'));
    h.mount.dispose();
  }
  // Suspension must release pending reads and clear busy/progress controls.
  {
    const h = setup(); await flush();
    let pending = 0;
    h.client.readDetail = (id, {signal}) => new Promise((resolve, reject) => {
      pending++;
      signal.addEventListener('abort', () => {pending--; reject(signal.reason);}, {once: true});
    });
    h.button('Select visible page items').fire('click');
    h.button('Review exact batch').fire('click');
    assert.ok(h.button('Cancel review'));
    h.mount.suspend(); h.mount.resume(); await flush();
    assert.equal(pending, 0);
    assert.equal(h.button('Cancel review'), undefined);
    assert.equal(h.button('Review exact batch').disabled, false);
    h.mount.dispose();
  }
  {
    const h = setup(); await flush();
    let aborted = false;
    h.client.verify = (id, {signal}) => new Promise((resolve, reject) => signal.addEventListener('abort', () => {
      aborted = true; reject(signal.reason);
    }, {once: true}));
    h.button('Verify integrity').fire('click');
    h.mount.suspend(); h.mount.resume(); await flush();
    assert.equal(aborted, true);
    assert.equal(h.button('Verify integrity').disabled, false);
    assert.ok(h.key('media.curation.tags').maxLength >= 64 * 128 + 63);
    assert.ok(h.key('media.curation.collections').maxLength >= 32 * 128 + 31);
    h.mount.dispose();
  }
  // Single and batch UI handlers must reuse a submitted proof's identity on retry.
  for (const batch of [false, true]) {
    const h = setup(); await flush();
    const keys = [], proposals = [];
    h.client.previewCuration = async ({items}) => {
      proposals.push(items);
      return {items: items.map(item => ({...item, would_change: true}))};
    };
    h.client.applyCuration = async ({preview, idempotencyKey}) => {
      keys.push(idempotencyKey);
      if (keys.length === 1) throw Error('Response lost after commit');
      return {replayed: true, items: preview.items.map(item => ({state: {
        ...h.detail(item.artifactId).curation, ...item.desired, revision: 1}}))};
    };
    if (batch) {h.button('Select visible page items').fire('click'); h.field('media.batch.tags', 'Warm, cinematic');}
    else h.field('media.curation.notes', 'Only notes changed');
    h.button(batch ? 'Review exact batch' : 'Review changes').fire('click'); await flush();
    assert.deepEqual([...proposals[0][0].desired.tags], ['Warm, cinematic']);
    if (!batch) assert.deepEqual([...proposals[0][0].desired.collections], ['Film, 2026']);
    const save = batch ? 'Apply reviewed batch' : 'Save changes';
    h.button(save).fire('click'); await flush();
    h.button(save).fire('click'); await flush();
    assert.equal(keys.length, 2); assert.equal(keys[0], keys[1]);
    assert.equal(h.button(save).disabled, true);
    h.mount.dispose();
  }

  const ids = Array.from({length: 8}, (_, i) => `item-${i}`);
  const desired = {tags: [], collections: [], notes: '', pinned: false};
  let active = 0, peak = 0;
  const progress = [];
  const client = {async readDetail(id) {active++; peak = Math.max(peak, active); await flush(); active--;
    return {curation: {revision: 0, change_token: id}};}, async previewCuration({items}) {return items;}};
  const items = await helpers.previewMediaCurationBatch(client, ids, desired, {onProgress: n => progress.push(n)});
  assert.equal(peak, 4); assert.equal(active, 0);
  assert.deepEqual(items.map(i => i.artifactId), ids);
  assert.deepEqual(progress, [1,2,3,4,5,6,7,8]);
  const cancelled = new AbortController(); cancelled.abort();
  await assert.rejects(helpers.previewMediaCurationBatch(client, ids, desired, {signal: cancelled.signal}), {name: 'AbortError'});
  let pending = 0, previews = 0;
  const slow = {readDetail(id, {signal}) {pending++; return new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => {pending--; reject(signal.reason);}, {once: true});
  });}, previewCuration() {previews++;}};
  await assert.rejects(helpers.previewMediaCurationBatch(slow, ids, desired, {timeoutMs: 10}), {name: 'TimeoutError'});
  assert.equal(pending, 0); assert.equal(previews, 0);
  console.log('Media regressions passed: lifecycle, drafts, caret, disclosure, labels, retry, bounded concurrency, cancellation and deadline.');
}
