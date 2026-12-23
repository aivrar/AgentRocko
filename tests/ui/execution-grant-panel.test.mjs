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

test('standing autonomy can be enabled, inspected, and revoked in one click', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let standingGrants = [];
  const calls = [];
  const client = {
    async executionGrantStatus() { return {grants: [], next_before_sequence: null}; },
    async standingGrantStatus(_handle, opts) { calls.push(['standing_status', opts]); return {capsule_id: 'rocko', grants: standingGrants}; },
    async grantStandingAutonomy(_handle, opts) {
      calls.push(['standing_grant', opts]);
      standingGrants = [{grant_id: 'sg-1', status: 'active', allowed_trigger_kinds: opts?.allowedTriggerKinds || ['schedule', 'agent'], daily_effects_used: 0, max_daily_effects: 100, max_effects_per_wake: 24, expires_at_ns: Date.UTC(2027, 2, 11) * 1e6}];
      return {capsule_id: 'rocko', grant_id: 'sg-1'};
    },
    async revokeStandingAutonomy(_handle, grantId) {
      calls.push(['standing_revoke', grantId]);
      standingGrants = [];
      return {capsule_id: 'rocko', grant_id: grantId};
    },
  };
  try {
    const made = createExecutionGrantPanel({client, handle: 'rocko'});
    const panel = made.element;
    let opened = false;
    made.onOpenStanding(() => { opened = true; });
    await find(panel, 'Refresh automatic permissions').listeners.click();
    assert.ok(find(panel, 'Standing autonomy (chat turns, scheduled & inter-agent wakes): off. Enabling grants 90 days of bounded hands-free actions for chat turns and wakes.'));
    assert.equal(made.standingButton.textContent, 'Enable standing autonomy (90d)');
    await find(panel, 'Enable standing autonomy (90 days)').listeners.click();
    assert.equal(calls.some(c => c[0] === 'standing_grant'), true);
    const grantCall = calls.find(c => c[0] === 'standing_grant');
    assert.deepEqual(grantCall[1].allowedTriggerKinds, ['schedule', 'agent', 'user_chat']);
    assert.equal(made.standingButton.textContent, 'Standing autonomy: ON (1)');
    await made.standingButton.listeners.click();
    assert.equal(opened, true);
    assert.equal(panel.open, true);
    assert.equal(calls.some(c => c[0] === 'standing_revoke'), false);
    assert.ok(find(panel, 'Revoke standing autonomy'));
    await find(panel, 'Revoke standing autonomy').listeners.click();
    assert.deepEqual(calls.at(-2), ['standing_revoke', 'sg-1']);
    assert.equal(made.standingButton.textContent, 'Enable standing autonomy (90d)');
    assert.equal(find(panel, 'Revoke standing autonomy'), undefined);
  } finally { globalThis.document = previous; }
});

test('clicking standing quick button before load or after status failure never silently creates a grant', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let failStanding = true;
  let failExecution = true;
  let grantCalls = 0;
  const client = {
    async executionGrantStatus() {
      if (failExecution) throw new Error('Execution grants down');
      return {grants: [], next_before_sequence: null};
    },
    async standingGrantStatus() {
      if (failStanding) throw new Error('Standing status unavailable');
      return {capsule_id: 'rocko', grants: []};
    },
    async grantStandingAutonomy() { grantCalls++; return {capsule_id: 'rocko', grant_id: 'sg-bad'}; },
  };
  try {
    const made = createExecutionGrantPanel({client, handle: 'rocko'});
    let opened = false;
    made.onOpenStanding(() => { opened = true; });
    assert.equal(made.standingButton.textContent, 'Standing autonomy: check');
    // Click before initial standing status load (and while both endpoints error): must open & inspect, never POST a grant.
    await made.standingButton.listeners.click();
    assert.equal(opened, true);
    assert.equal(made.element.open, true);
    assert.equal(grantCalls, 0);
    assert.equal(made.standingButton.textContent, 'Standing autonomy: check');
    // Even if executionGrantStatus still fails, once standingGrantStatus succeeds it loads and unlocks the label.
    failStanding = false;
    await made.standingButton.listeners.click();
    assert.equal(grantCalls, 0);
    assert.equal(made.standingButton.textContent, 'Enable standing autonomy (90d)');
  } finally { globalThis.document = previous; }
});

test('wakes-only standing grant labels add-chat, places standing controls at top, and focuses enable button', async () => {
  const previous = globalThis.document;
  let focused = null;
  let scrolled = false;
  globalThis.document = {
    createElement: tag => {
      const n = new Node(tag);
      n.focus = () => { focused = n; };
      n.scrollIntoView = () => { scrolled = true; };
      return n;
    },
  };
  let standingGrants = [{
    grant_id: 'sg-wakes',
    status: 'active',
    allowed_trigger_kinds: ['schedule', 'agent'],
    daily_effects_used: 4,
    max_daily_effects: 100,
    max_effects_per_wake: 24,
    expires_at_ns: Date.UTC(2027, 2, 11) * 1e6,
  }];
  let grantCalls = 0;
  const client = {
    async executionGrantStatus() { return {grants: [{request_id: 'old-req', state: 'active', effects_used: 1, max_effects: 10}], next_before_sequence: null}; },
    async standingGrantStatus() { return {capsule_id: 'rocko', grants: standingGrants}; },
    async grantStandingAutonomy(_handle, opts) {
      grantCalls++;
      standingGrants = [...standingGrants, {
        grant_id: 'sg-chat',
        status: 'active',
        allowed_trigger_kinds: opts.allowedTriggerKinds,
        daily_effects_used: 0,
        max_daily_effects: 100,
        max_effects_per_wake: 24,
        expires_at_ns: Date.UTC(2027, 2, 11) * 1e6,
      }];
      return {capsule_id: 'rocko', grant_id: 'sg-chat'};
    },
  };
  try {
    const made = createExecutionGrantPanel({client, handle: 'rocko'});
    const panel = made.element;
    await made.refreshStanding();
    assert.equal(made.standingButton.textContent, 'Standing autonomy: wakes only (add chat)');
    // Standing controls appear immediately after <summary> (index 1), above Refresh/receipts.
    const enableBtn = find(panel, 'Enable standing autonomy (90 days)');
    assert.ok(panel.children[1].children.includes(enableBtn));
    await made.standingButton.listeners.click();
    assert.equal(panel.open, true);
    assert.equal(grantCalls, 0);
    assert.equal(scrolled, true);
    assert.equal(focused, enableBtn);
    await enableBtn.listeners.click();
    assert.equal(grantCalls, 1);
    assert.equal(made.standingButton.textContent, 'Standing autonomy: ON (2)');
  } finally { globalThis.document = previous; }
});

test('checkUnlocked prefers fast fullAutoStopsStatus and auto-recovers from transient timeouts', async () => {
  const previous = globalThis.document; globalThis.document = {createElement: tag => new Node(tag)};
  let fastCalls = 0;
  let fullCalls = 0;
  const client = {
    async fullAutoStopsStatus() {
      fastCalls++;
      if (fastCalls === 1) throw Object.assign(new Error('The request timed out. Review saved activity before retrying.'), {code: 'request.timeout'});
      return {grants: [], next_before_sequence: null, never_asks: false, runs_without_asking: []};
    },
    async executionGrantStatus() {
      fullCalls++;
      return {grants: [], next_before_sequence: null, never_asks: false, runs_without_asking: []};
    },
  };
  try {
    const made = createExecutionGrantPanel({client, handle: 'rocko'});
    await made.checkUnlocked({retryDelays: [15]});
    assert.equal(fastCalls, 1);
    assert.equal(fullCalls, 0);
    assert.equal(made.banner.hidden, false);
    assert.match(made.banner.textContent, /timed out/);
    await new Promise((resolve) => setTimeout(resolve, 60));
    assert.equal(fastCalls, 2);
    assert.equal(fullCalls, 0);
    assert.equal(made.banner.hidden, true);
    assert.equal(made.banner.textContent, '');
  } finally { globalThis.document = previous; }
});
