import test from 'node:test';
import assert from 'node:assert/strict';
import {createExecutionGrantPanel} from '../../src/agent_rocko/ui/execution-grant-panel.js';

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.textContent = ''; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener(type, fn) { this.listeners[type] = fn; }
}
function find(root, text) { if (root.textContent === text) return root; return root.children.map(child => find(child, text)).find(Boolean); }

test('permissions are lazy, paged, revocable by exact request and never reissued', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  const calls = []; let revoked = false;
  const client = {
    async executionGrantStatus(_handle, before) {
      calls.push(['read',before]);
      return {grants:[{request_id:'original-task',state:revoked ? 'revoked':'active',effects_used:2,max_effects:32,allow_public_research:true}],next_before_sequence:before ? null:42};
    },
    async revokeExecutionGrant(_handle, request) { calls.push(['revoke',request]); revoked = true; }
  };
  try {
    const panel = createExecutionGrantPanel({client,handle:'rocko'}).element;
    assert.deepEqual(calls, []);
    await find(panel,'Refresh automatic permissions').listeners.click();
    assert.equal(find(panel,'Earlier automatic permissions').hidden, false);
    assert.ok(find(panel,'Includes public web research within the same action limit.'));
    await find(panel,'Earlier automatic permissions').listeners.click();
    assert.deepEqual(calls.at(-1), ['read',42]);
    await find(panel,'Revoke automatic permission').listeners.click();
    assert.deepEqual(calls.at(-2), ['revoke','original-task']);
    assert.equal(find(panel,'Revoke automatic permission'), undefined);
    assert.match(panel.children.at(-2).textContent, /does not undo completed/);
  } finally { globalThis.document = previous; }
});

test('failed revoke stays unconfirmed and detached views do not send commands', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let mounted = true, revokes = 0;
  try {
    const panel = createExecutionGrantPanel({handle:'rocko',isMounted:()=>mounted, client:{
      async executionGrantStatus() { return {grants:[{request_id:'task',state:'active',effects_used:0,max_effects:1}],next_before_sequence:null}; },
      async revokeExecutionGrant() { revokes++; throw new Error('Connection lost'); }
    }}).element;
    await find(panel,'Refresh automatic permissions').listeners.click();
    await find(panel,'Revoke automatic permission').listeners.click();
    assert.match(panel.children.at(-2).textContent, /Revocation unconfirmed: Connection lost/);
    mounted = false;
    await find(panel,'Revoke automatic permission').listeners.click();
    assert.equal(revokes,1);
  } finally { globalThis.document = previous; }
});


test('the Full auto warning reads once, only when asked, and shows what Settings let run', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let reads = 0, reply = {grants: [], next_before_sequence: null, never_asks: true, runs_without_asking: ['folder_access', 'research', 'runtime_stops', 'write_back']};
  const client = {async executionGrantStatus() { reads++; if (reply instanceof Error) throw reply; return reply; }};
  try {
    const made = createExecutionGrantPanel({client, handle: 'rocko'});
    assert.equal(reads, 0); assert.equal(made.banner.hidden, true);  // Source218: lazy until Full auto is chosen.
    await made.checkUnlocked(); await made.checkUnlocked();
    assert.equal(reads, 1); assert.equal(made.banner.hidden, false);
    assert.match(made.banner.textContent, /never asks is on/);
    reply = {grants: [], next_before_sequence: null, never_asks: false, runs_without_asking: ['write_back']};
    const one = createExecutionGrantPanel({client, handle: 'rocko'}); await one.checkUnlocked();
    assert.equal(one.banner.textContent, 'Settings let Full auto run these without asking: writing back into your folders.');
    reply = {grants: [], next_before_sequence: null, never_asks: false, runs_without_asking: []};
    const none = createExecutionGrantPanel({client, handle: 'rocko'}); await none.checkUnlocked();
    assert.equal(none.banner.hidden, true);
    reply = new Error('Connection lost');
    const failed = createExecutionGrantPanel({client, handle: 'rocko'}); await failed.checkUnlocked();
    assert.match(failed.banner.textContent, /Could not read which Full auto stops are on: Connection lost/);
    assert.equal(failed.banner.hidden, false);
  } finally { globalThis.document = previous; }
});


test('the warning names the repo-copy level', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  try {
    const made = createExecutionGrantPanel({handle: 'rocko', client: {async executionGrantStatus() {
      return {grants: [], next_before_sequence: null, never_asks: false, runs_without_asking: ['workspace_edits']}; }}});
    await made.checkUnlocked();
    assert.equal(made.banner.textContent, 'Settings let Full auto run these without asking: editing your repo copies.');
  } finally { globalThis.document = previous; }
});
