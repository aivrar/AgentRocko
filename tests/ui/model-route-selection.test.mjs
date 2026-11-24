import assert from 'node:assert/strict';
import test from 'node:test';
import { GovernanceClient } from '../../src/agent_rocko/ui/governance-client.js';
import { createModelRouteSelectionPanel } from '../../src/agent_rocko/ui/model-route-selection-panel.js';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ''; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(' '); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, value) { this.listeners[key] = value; }
}
const all = (root, predicate) => [root, ...root.children.flatMap(child => all(child, () => true))].filter(predicate);
const routes = ['one', 'two'].map(route_ref => ({route_ref, model:route_ref, provider_id:'local'}));
const response = (refs, selected = refs[0]) => ({schema_version:1, scope:'pre_dispatch',
  state: selected ? 'selected' : 'unavailable', selected_route_ref:selected,
  candidates:refs.map(route_ref => ({route_ref, eligible:route_ref === selected, reasons:route_ref === selected ? [] : ['busy']}))});

test('preferred routes stay explicit, ordered and local by default; refresh preserves preferences', async () => {
  const old = globalThis.document; globalThis.document = {createElement:tag => new Node(tag)};
  try {
    const calls = [], selected = [];
    const panel = createModelRouteSelectionPanel({getRole:() => 'worker', onSelect:ref => selected.push(ref),
      client:{selectModelRoute:async criteria => {calls.push(criteria); return response(criteria.candidate_route_refs);}}});
    panel.setRoutes(routes);
    const choose = all(panel.root, n => n.tagName === 'button' && n.textContent === 'Choose model')[0];
    await choose.listeners.click(); assert.equal(calls.length,0);
    for (const box of all(panel.root,n => n.type === 'checkbox')) {box.checked = true; box.listeners.change();}
    all(panel.root,n => n.attributes['aria-label'] === 'Move two up')[0].listeners.click();
    panel.setRoutes(routes);
    await choose.listeners.click();
    assert.deepEqual(calls,[{candidate_route_refs:['two','one'],role:'worker',minimum_context_tokens:16384,privacy:'local_only'}]);
    assert.deepEqual(selected,['two']); assert.match(panel.root.textContent,/one: busy/);
  } finally {globalThis.document = old;}
});

test('a response to stale preferences or a changed role cannot apply a model', async () => {
  const old = globalThis.document; globalThis.document = {createElement:tag => new Node(tag)};
  try {
    let resolve, role = 'worker'; const selected = [];
    const panel = createModelRouteSelectionPanel({getRole:() => role, onSelect:ref => selected.push(ref),
      client:{selectModelRoute:() => new Promise(done => {resolve = done;})}});
    panel.setRoutes(routes);
    const box = all(panel.root,n => n.type === 'checkbox')[0]; box.checked = true; box.listeners.change();
    const choose = all(panel.root,n => n.tagName === 'button' && n.textContent === 'Choose model')[0];
    let pending = choose.listeners.click(); assert.equal(choose.disabled,true);
    const context = all(panel.root,n => n.type === 'number')[0]; context.value='8192'; context.listeners.input();
    resolve(response(['one'])); await pending;
    pending = choose.listeners.click(); role='reviewer'; resolve(response(['one'])); await pending;
    assert.deepEqual(selected,[]); assert.match(panel.root.textContent,/Preferences changed/); assert.equal(choose.disabled,false);
  } finally {globalThis.document = old;}
});

test('route selection is read-only and rejects results outside the exact candidate list', async () => {
  const calls = []; let result = response(['one','two']);
  const client = new GovernanceClient({invoke:async (path,options) => {calls.push({path,options}); return {selection:result};}});
  const request = {candidate_route_refs:['one','two'],role:'worker',minimum_context_tokens:16384,privacy:'local_only'};
  assert.equal((await client.selectModelRoute(request)).selected_route_ref,'one');
  assert.equal(calls[0].path,'/models/fleet'); assert.equal(calls[0].options.readOnly,true);
  assert.deepEqual(calls[0].options.body,{action:'routes',selection:request});
  for (const malformed of [response(['two','one']), response(['one','two'],'outside'),
    {...result,candidates:[null,result.candidates[1]]}, {...result,candidates:result.candidates.map(row => ({...row,eligible:false}))}]) {
    result=malformed; await assert.rejects(client.selectModelRoute(request),/Invalid model selection response/);
  }
  result=response(['one','two'],null); assert.equal((await client.selectModelRoute(request)).state,'unavailable');
  const before=calls.length;
  await assert.rejects(client.selectModelRoute({...request,candidate_route_refs:['one','one']}));
  assert.equal(calls.length,before);
});
