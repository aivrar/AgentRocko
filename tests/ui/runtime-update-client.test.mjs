import assert from 'node:assert/strict';
import test from 'node:test';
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

test('selected version validates without confusing the bundled offer or a removed installation', () => {
  const data=inventory();data.entries[0].selected_release={scope_id:'a'.repeat(64),version:'1',ref:'b'.repeat(40)};
  data.entries[0].offered_version='old';
  assert.equal(validateRuntimeUpdates(data),data);
  data.entries[0].installed_version=null;
  assert.equal(validateRuntimeUpdates(data),data);
  data.entries[0].installed_version='different';
  assert.throws(()=>validateRuntimeUpdates(data),/selected runtime release/);
});
