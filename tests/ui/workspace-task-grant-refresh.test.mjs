import assert from 'node:assert/strict';
import test from 'node:test';
import {createWorkspaceTaskPermissions} from '../../src/agent_rocko/ui/workspace-task-permissions.js';

class Element {
  constructor(tag) { Object.assign(this, {tag, children:[], listeners:{}, value:'', _text:''}); }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(''); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener(name, fn) { this.listeners[name] = fn; }
}
const find = (root, predicate) => predicate(root) ? root : root.children.map(n => find(n, predicate)).find(Boolean);
const flush = () => new Promise(resolve => setImmediate(resolve));
const receipt = {experiment_id:'copy', next_before_sequence:null, grants:[{
  request_id:'new-request', state:'active', expires_at_ms:2000000000000, writes_used:0, runs_used:0,
  options:{experiment_id:'copy', editable_paths:['task.py'], commands:[], max_writes:6, max_runs:0}
}]};

function setup(statusReader, revoke = async () => {}) {
  const original = globalThis.document;
  globalThis.document = {createElement:tag => new Element(tag), createTextNode:text => {
    const node = new Element('text'); node.textContent = text; return node;
  }};
  let state = {workspaceTaskDraft:null, workspaceTaskDraftError:null, isolatedBuildDraft:null,
    sendAllowed:true, phase:'ready', turns:[], activeTurn:null, activityTurns:[]};
  let mounted = true, panel;
  const client = {state:() => state, workspaceTaskStatus:statusReader, revokeWorkspaceTask:revoke,
    setWorkspaceTaskDraft(_handle, draft) { state = {...state, workspaceTaskDraft:draft}; panel.update(state); }};
  panel = createWorkspaceTaskPermissions({client, handle:{}, isMounted:() => mounted});
  panel.update(state);
  return {panel, restore:() => {globalThis.document = original;}, unmount:() => {mounted = false;},
    update(values) { state = {...state, ...values}; panel.update(state); },
    authorized(requestId = 'new-request') { this.update({phase:'streaming', sendAllowed:false,
      activeTurn:{requestId}, activityTurns:[{requestId, entries:[{
        activity_id:'workspace-task-authorization', kind:'system', status:'completed'
      }]}]}); }};
}

test('new grant becomes visible during work, including when its confirmation races an older read', async () => {
  let reads = 0, finishOldRead;
  const fixture = setup(() => {
    reads += 1;
    if (reads === 1) return new Promise(resolve => {finishOldRead = resolve;});
    return Promise.resolve(receipt);
  });
  try {
    const panel = fixture.panel.element;
    panel.open = true; panel.listeners.toggle();
    fixture.update({phase:'streaming', sendAllowed:false, activeTurn:{requestId:'new-request'}});
    assert.equal(reads, 1, 'sending alone is not proof that a grant exists');
    fixture.authorized();
    assert.equal(reads, 1, 'coalesce behind the in-flight status read');
    finishOldRead({experiment_id:'copy', grants:[], next_before_sequence:null});
    await flush(); await flush();
    assert.equal(reads, 2, 'read once after the confirmed grant, without waiting for the model');
    assert.match(panel.textContent, /active.*0\/6 writes/);
    const revoke = find(panel, n => n.tag === 'button' && n.textContent === 'Revoke permission');
    assert.ok(revoke && !revoke.disabled, 'revocation must be reachable while the model works');
    for (let i = 0; i < 5; i++) fixture.authorized();
    await flush();
    assert.equal(reads, 2, 'repeated activity snapshots must not poll');
    panel.open = false;
    fixture.authorized('another-request');
    assert.equal(reads, 2, 'closed panels do no background reads');
    panel.open = true; panel.listeners.toggle(); await flush();
    assert.equal(reads, 3, 'reopening refreshes the invalidated saved list');
  } finally { fixture.restore(); }
});

test('a build choice for the same message does not lock workspace permission (Source133)', async () => {
  const fixture = setup(() => Promise.resolve(receipt));
  try {
    const panel = fixture.panel.element;
    panel.open = true; panel.listeners.toggle(); await flush(); await flush();
    fixture.update({isolatedBuildDraft:1});
    const enable = find(panel, n => n.tag === 'input' && n.type === 'checkbox');
    assert.ok(enable, 'the panel has its enable box');
    assert.equal(enable.disabled, false);
  } finally { fixture.restore(); }
});

test('a pending grant refresh does not outlive its unmounted panel', async () => {
  let reads = 0, finish;
  const fixture = setup(() => {reads += 1; return new Promise(resolve => {finish = resolve;});});
  try {
    fixture.panel.element.open = true; fixture.panel.element.listeners.toggle();
    fixture.authorized(); fixture.unmount();
    finish({experiment_id:'copy', grants:[], next_before_sequence:null});
    await flush(); await flush();
    assert.equal(reads, 1);
    assert.doesNotMatch(fixture.panel.element.textContent, /active.*0\/6 writes/);
  } finally { fixture.restore(); }
});

for (const mounted of [true, false]) {
  test(`queued grant refresh settles after failed revoke (mounted=${mounted})`, async () => {
    let reads = 0, rejectRevoke;
    const fixture = setup(() => { reads += 1; return Promise.resolve(receipt); },
      () => new Promise((_resolve, reject) => { rejectRevoke = reject; }));
    try {
      const panel = fixture.panel.element;
      panel.open = true; panel.listeners.toggle(); await flush();
      const revoke = find(panel, n => n.tag === 'button' && n.textContent === 'Revoke permission');
      const pending = revoke.listeners.click();
      fixture.authorized();
      assert.equal(reads, 1, 'status read waits until revocation settles');
      if (!mounted) fixture.unmount();
      rejectRevoke(new Error('connection ended before confirmation'));
      await pending; await flush();
      assert.equal(reads, mounted ? 2 : 1, 'drain once after failure only if still mounted');
      if (mounted) {
        for (let i = 0; i < 4; i++) fixture.authorized();
        await flush();
        assert.equal(reads, 2, 'no repeated fetch from repeated activity');
      }
    } finally { fixture.restore(); }
  });
}

test('pending-message status refreshes once when the accepted request starts its model', async () => {
  let reads = 0;
  const waiting = {...receipt, grants:[{...receipt.grants[0], state:'pending_message'}]};
  const fixture = setup(() => Promise.resolve(++reads === 1
    ? {...receipt, grants:[]} : reads === 2 ? waiting : receipt));
  try {
    const panel = fixture.panel.element;
    panel.open = true; panel.listeners.toggle(); await flush();
    fixture.authorized(); await flush();
    assert.match(panel.textContent, /Waiting for message/);
    for (let step = 1; step <= 4; step++) {
      fixture.update({activityTurns:[{requestId:'new-request', entries:[
        {activity_id:'workspace-task-authorization',kind:'system',status:'completed'},
        {activity_id:`model-${step}`,kind:'model',status:'running'}
      ]}]});
      await flush();
    }
    assert.equal(reads, 3, 'one follow-up for accepted execution, not one per model step');
    assert.match(panel.textContent, /active.*0\/6 writes/);
    assert.doesNotMatch(panel.textContent, /Waiting for message/);
  } finally { fixture.restore(); }
});

test('successful revoke drains one queued read and keeps it busy until settlement', async () => {
  let reads = 0, finishRevoke, finishRead;
  const fixture = setup(() => ++reads === 1 ? Promise.resolve(receipt)
    : new Promise(resolve => { finishRead = resolve; }),
    () => new Promise(resolve => { finishRevoke = resolve; }));
  try {
    const panel = fixture.panel.element;
    panel.open = true; panel.listeners.toggle(); await flush();
    const revoke = find(panel, n => n.tag === 'button' && n.textContent === 'Revoke permission');
    const pending = revoke.listeners.click();
    fixture.authorized(); finishRevoke(); await flush();
    assert.equal(reads, 2, 'queued refresh also satisfies the successful revoke refresh');
    finishRead(receipt); await pending; await flush();
    assert.equal(reads, 2, 'no duplicate refresh after a successful revoke');
    for (let i = 0; i < 4; i++) fixture.authorized();
    await flush();
    assert.equal(reads, 2);
  } finally { fixture.restore(); }
});
