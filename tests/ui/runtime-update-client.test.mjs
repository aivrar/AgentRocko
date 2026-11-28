import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {createRuntimeUpdateClient, createRuntimeUpdateMonitor, validateRuntimeUpdates} from '../../src/agent_rocko/ui/runtime-update-client.js';

function inventory() {
  return {schema_version:1, automatic_installation_from_upstream:false, notice:'Metadata only', check_active:false,
    entries:[{id:'inference.strata',name:'Strata',installed_version:'1',offered_version:'1',
      qualified_update_available:false, requires_idle_engine:true,installation_path:'review_installation',
      upstream:{ref:'2',error:null,differs:true,newer:true,stale:false}}], jobs:{jobs:[]}};
}
const job = () => ({job_id:'runtime-update-'+'a'.repeat(40),state:'completed',active:false,revision:2,
  message:'Version preserved.',created_at_ns:Date.now()*1e6});

test('client keeps exact actions, validates saved jobs, and rejects install authority from upstream', async () => {
  const calls = [];
  const client = createRuntimeUpdateClient({invoke:async (url, options) => {calls.push([url, options]); return options.body ? job() : inventory();}});
  await client.read();
  await client.request('runtime_cli_update',{action:'wrong',component_ids:['cli.grok'],confirmed:true,operation_id:'once'});
  assert.equal(calls[1][1].body.action,'runtime_cli_update');
  assert.equal(calls[1][1].body.operation_id,'once');
  assert.throws(() => validateRuntimeUpdates({...inventory(),automatic_installation_from_upstream:true}));
  const invalid = inventory(); invalid.jobs.jobs=[{...job(),revision:0}];
  assert.throws(() => validateRuntimeUpdates(invalid));
});

test('one bounded monitor coalesces reads, deduplicates outcomes across reload, and aborts when hidden', async () => {
  let resolve, signal, calls=0, scheduled=null, stored=null;
  const storage={getItem:()=>stored,setItem:(_key,value)=>{stored=value;}};
  const notices=[];
  const client={read:arg=>{calls++;signal=arg;return new Promise(done=>{resolve=done;});}};
  const options={client,notify:text=>notices.push(text),storage,setTimer:callback=>{scheduled=callback;return 1;},clearTimer:()=>{scheduled=null;}};
  const monitor=createRuntimeUpdateMonitor(options);
  monitor.start(); const pending=monitor.refresh(); monitor.refresh();
  assert.equal(calls,1);
  const data=inventory();data.jobs.jobs=[job()]; resolve(data); await pending;
  assert.equal(notices.length,2);assert.ok(scheduled);
  const second=monitor.refresh();monitor.suspend();assert.equal(signal.aborted,true);
  resolve(data);await second;assert.equal(scheduled,null);assert.equal(notices.length,2);
  monitor.stop();await assert.rejects(monitor.refresh(),/closed/);
  const restarted=createRuntimeUpdateMonitor({...options,client:{read:async()=>data}});
  await restarted.refresh();assert.equal(notices.length,2);restarted.stop();
});

test('only installed entries with newer releases are listed and remembered', async () => {
  const data = inventory();
  const entry = data.entries[0];
  data.entries = [
    {...entry, id:'inference.absent', name:'Absent', installed_version:null},
    {...entry, id:'inference.older', name:'Older', upstream:{...entry.upstream, ref:'0', newer:false}}
  ];
  let stored = null;
  const storage = {getItem:()=>stored, setItem:(_key,value)=>{stored=value;}};
  const notices = [];
  const monitor = createRuntimeUpdateMonitor({client:{read:async()=>data}, notify:text=>notices.push(text), storage});
  await monitor.refresh();
  assert.deepEqual(notices, []);
  assert.equal(stored, '{}');
  data.entries.push(...['One', 'Two', 'Three', 'Four'].map(name => ({
    ...entry, id:`inference.${name.toLowerCase()}`, name
  })));
  await monitor.refresh();
  assert.deepEqual(notices, [
    'Newer upstream releases available for One, Two, Three and 1 more. Review them in Settings > System > Runtime updates. Nothing was installed.'
  ]);
  await monitor.refresh();
  assert.equal(notices.length, 1);
  monitor.stop();
});

// The App's own recordFeedback and topbar elements, run against a minimal DOM.
function appNotices() {
  const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
  const declaration = (name, next) => source.slice(source.indexOf(`function ${name}(`), source.indexOf(`function ${next}(`));
  const nodes = new Map(), timers = new Map();
  class Node {
    constructor(textContent) {
      Object.assign(this, {textContent, dataset:{}, children:[], listeners:{}, hidden:false, open:false});
    }
    get childElementCount() { return this.children.length; }
    get firstElementChild() { return this.children[0]; }
    append(...nodes) { this.children.push(...nodes); }
    prepend(node) { this.children.unshift(node); node.parent = this; }
    after(node) {
      const siblings = this.parent.children;
      siblings.splice(siblings.indexOf(this) + 1, 0, node);
      node.parent = this.parent;
    }
    addEventListener(name, listener) { this.listeners[name] = listener; }
    querySelector() { return this; }
    focus() {}
  }
  const getElementById = id => {
    if (!nodes.has(id)) nodes.set(id, new Node(''));
    return nodes.get(id);
  };
  const notify = vm.runInNewContext(
    `let feedbackReminder = null; ${declaration('recordFeedback', 'openShutdownDialog')}
     ${declaration('cacheElements', 'suspendBrowserFoundation')} cacheElements(); recordFeedback;`,
    {elements:{}, runtime:{}, MAX_FEEDBACK_ENTRIES:30, FEEDBACK_REMINDER_MS:3600000,
      element:(_tag, _class, value) => new Node(value), observeSelectedTabVisibility() {},
      document:{getElementById, querySelector:getElementById, addEventListener() {}},
      setTimeout(callback) { const key = Symbol(); timers.set(key, callback); return key; },
      clearTimeout(key) { timers.delete(key); }}
  );
  return {notify, getElementById, timers};
}

test('App notices keeps a successful account update in history and only reminds for action', async () => {
  const {notify, getElementById, timers} = appNotices();
  const data = inventory();
  data.entries = [];
  const account = {component_id:'cli.claude', installed_version:'0.2.189', update_phase:'updated'};
  const completed = {...job(), message:'SDK 0.2.189 was installed and selected with bundled runtime 2.1.332.',
    request:{action:'cli_update', component_ids:['cli.claude']}, result:{components:[account]}};
  data.jobs.jobs = [completed]; // Existing saved jobs lack the new wording field.
  const monitor = createRuntimeUpdateMonitor({client:{read:async () => data}, notify});
  const control = getElementById('feedback-snooze'), region = getElementById('workspace-feedback');
  const history = getElementById('feedback-history');
  await monitor.refresh();
  assert.equal(getElementById('feedback-latest').textContent,
    "Claude's software is installed (version 0.2.189). Nothing else is needed.");
  assert.equal(history.children[0].title, completed.job_id);
  assert.equal(history.children[0].children[1].textContent,
    "Claude's software is installed (version 0.2.189). Nothing else is needed.");
  assert.equal(control.textContent, 'OK');
  region.open = true;
  control.listeners.click();
  assert.equal(region.open, false);
  assert.equal(region.dataset.unread, 'false');
  assert.equal(timers.size, 0);
  await monitor.refresh();
  assert.equal(history.children.length, 1);

  const failed = {...completed, job_id:'runtime-update-' + 'b'.repeat(40), state:'failed',
    result:{components:[{...account, update_phase:'failed',
      notice:'The software update for Claude could not be finished.'}]}};
  data.jobs.jobs.push(failed);
  await monitor.refresh();
  assert.equal(getElementById('feedback-latest').textContent,
    'The software update for Claude could not be finished. Open Settings > System > Runtime updates and choose Try again.');
  assert.equal(control.textContent, 'Remind me later');
  region.open = true;
  region.listeners.toggle();
  // Another account's success never displaces Claude's open failure notice.
  const grok = {...completed, request:{action:'cli_update', component_ids:['cli.grok']},
    result:{components:[{...account, component_id:'cli.grok'}]}};
  data.jobs.jobs.push({...grok, job_id:'runtime-update-' + 'c'.repeat(40)});
  await monitor.refresh();
  assert.equal(control.textContent, 'Remind me later');
  assert.equal(history.children[0].title, failed.job_id);
  assert.equal(history.children[1].title, data.jobs.jobs[2].job_id);
  control.listeners.click();
  assert.equal(region.dataset.unread, 'false');
  assert.equal(timers.size, 1);
  data.jobs.jobs.push({...grok, job_id:'runtime-update-' + 'd'.repeat(40)});
  await monitor.refresh();
  assert.equal(control.textContent, 'Remind me later');
  assert.equal(region.dataset.unread, 'false');
  [...timers.values()][0]();
  assert.equal(region.dataset.unread, 'true');
  assert.equal(history.children.length, 4);
  monitor.stop();
});

test('account notices distinguish cleanup, late stop, mixed outcomes, and a blocked Codex profile', async () => {
  const data = inventory(), notices = [];
  data.entries = [];
  const account = {component_id:'cli.claude', installed_version:'0.2.189', update_phase:'updated'};
  const saved = {...job(), request:{action:'cli_update', component_ids:['cli.claude']}};
  const cleanup = "Claude's software is installed (version 0.2.189) and works. Cleaning up the older copy did not finish; AR will try again at the next update.";
  data.jobs.jobs = [
    {...saved, result:{components:[{...account, notice:cleanup, detail:'Release cleanup did not finish.'}]}},
    {...saved, job_id:'runtime-update-' + 'b'.repeat(40), message:'Release installed. Stop arrived after selection.',
      result:{components:[{...account, notice:"Claude's software is installed (version 0.2.189)."}]}},
    {...saved, job_id:'runtime-update-' + 'c'.repeat(40), state:'cancelled',
      request:{action:'cli_update', component_ids:['cli.codex', 'cli.grok']},
      result:{components:[{component_id:'cli.codex', update_phase:'failed'}, {component_id:'cli.grok', update_phase:'cancelled'}]}},
    {...saved, job_id:'runtime-update-' + 'd'.repeat(40), state:'failed',
      request:{action:'cli_update', component_ids:['cli.codex']},
      result:{components:[{component_id:'cli.codex', update_phase:'failed',
        detail:'The reviewer profile has a custom config.toml that the Codex SDK cannot ignore.'}]}},
  ];
  const monitor = createRuntimeUpdateMonitor({client:{read:async () => data},
    notify:(message, {needsAction}) => notices.push([message, needsAction])});
  await monitor.refresh();
  assert.deepEqual(notices, [
    [cleanup, false],
    ["The stop came after Claude's software was already changed. It is installed (version 0.2.189).", false],
    ["The software update for Codex could not be finished.\nThe software update for Grok stopped.\nOpen Settings > System > Runtime updates and choose Try again for Codex.", true],
    ["Codex's software could not be changed because its reviewer profile has a custom config.toml. Move that file out of the profile's .codex folder.", true],
  ]);
  monitor.stop();
});

test('a newer finished job is told after an older one whatever order the server lists them in', async () => {
  const data = inventory(), notices = [];
  data.entries = [];
  const account = {component_id:'cli.codex', installed_version:'0.172.0', update_phase:'updated'};
  const saved = {...job(), request:{action:'cli_update', component_ids:['cli.codex']}};
  const older = {...saved, job_id:'runtime-update-' + 'f'.repeat(40), state:'failed', created_at_ns:saved.created_at_ns - 1e9,
    result:{components:[{...account, update_phase:'failed'}]}};
  const newer = {...saved, job_id:'runtime-update-' + '0'.repeat(40), result:{components:[account]}};
  data.jobs.jobs = [newer, older];
  const monitor = createRuntimeUpdateMonitor({client:{read:async () => data},
    notify:(message, {jobId}) => notices.push([jobId, message])});
  await monitor.refresh();
  assert.deepEqual(notices.map(([jobId]) => jobId), [older.job_id, newer.job_id]);
  assert.match(notices.at(-1)[1], /installed \(version 0\.172\.0\)/);
  assert.deepEqual(data.jobs.jobs, [newer, older], 'the saved inventory keeps its order');
  monitor.stop();
});

test('CX6: a newer completed Codex update replaces an older failed one in the topbar; history keeps both', async () => {
  const {notify, getElementById} = appNotices();
  const data = inventory();
  data.entries = [];
  const account = {component_id:'cli.codex', installed_version:'0.172.0', update_phase:'updated'};
  const saved = {...job(), request:{action:'cli_update', component_ids:['cli.codex']}};
  const older = {...saved, job_id:'runtime-update-' + 'f'.repeat(40), state:'failed', created_at_ns:saved.created_at_ns - 1e9,
    result:{components:[{...account, update_phase:'failed'}]}};
  const newer = {...saved, job_id:'runtime-update-' + '0'.repeat(40), result:{components:[account]}};
  data.jobs.jobs = [newer, older];
  const monitor = createRuntimeUpdateMonitor({client:{read:async () => data}, notify});
  const latest = getElementById('feedback-latest'), control = getElementById('feedback-snooze');
  const history = getElementById('feedback-history');
  await monitor.refresh();
  assert.equal(latest.textContent, "Codex's software is installed (version 0.172.0). Nothing else is needed.");
  assert.equal(control.textContent, 'OK');
  assert.deepEqual(history.children.map(item => item.title), [newer.job_id, older.job_id]);
  assert.equal(history.children[1].children[1].textContent,
    'The software update for Codex could not be finished. Open Settings > System > Runtime updates and choose Try again.');

  // A later Codex failure shows; an unrelated Grok success stays behind it in history.
  const failedAgain = {...older, job_id:'runtime-update-' + '1'.repeat(40), created_at_ns:saved.created_at_ns + 1e9};
  const grok = {...saved, job_id:'runtime-update-' + '2'.repeat(40), created_at_ns:saved.created_at_ns + 2e9,
    request:{action:'cli_update', component_ids:['cli.grok']}, result:{components:[{...account, component_id:'cli.grok'}]}};
  data.jobs.jobs.push(failedAgain, grok);
  await monitor.refresh();
  assert.match(latest.textContent, /^The software update for Codex could not be finished\./);
  assert.equal(control.textContent, 'Remind me later');
  assert.deepEqual(history.children.slice(0, 2).map(item => item.title), [failedAgain.job_id, grok.job_id]);
  monitor.stop();
});

test('selected version validates without confusing the bundled offer or a removed installation', () => {
  const data=inventory();data.entries[0].selected_release={scope_id:'a'.repeat(64),version:'1',ref:'b'.repeat(40)};
  data.entries[0].offered_version='old';
  assert.equal(validateRuntimeUpdates(data),data);
  data.entries[0].installed_version=null;
  assert.equal(validateRuntimeUpdates(data),data);
  data.entries[0].installed_version='different';
  assert.throws(()=>validateRuntimeUpdates(data),/selected runtime release/);
});
