import assert from 'node:assert/strict';
import test from 'node:test';
import {createRuntimeUpdatePanel} from '../../src/agent_rocko/ui/runtime-update-panel.js';

class Node {
  constructor(tag) {this.tagName=tag;this.children=[];this.dataset={};this.listeners={};this._text='';}
  set textContent(value){this._text=String(value);this.children=[];}
  get textContent(){return this._text+this.children.map(child=>child.textContent).join('');}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;this._text='';}
  setAttribute(){}
  addEventListener(name,fn){this.listeners[name]=fn;}
}
function all(root, predicate) {return [root,...root.children.flatMap(child=>all(child,()=>true))].filter(predicate);}
function button(root,label) {const [node]=all(root,node=>node.tagName==='button'&&node.textContent===label);assert.ok(node,label);return node;}
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('panel confirms only selected CLIs, preserves the exact uncertain request, and offers cancellation', async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  let listener,unsubscribed=0,fail=true;
  const calls=[],navigation=[];
  const job={job_id:'runtime-update-'+'b'.repeat(40),state:'running',active:true,revision:2,message:'Downloading',created_at_ns:Date.now()*1e6};
  const data={check_active:false,notice:'Metadata only',jobs:{jobs:[job]},entries:[{id:'inference.strata',name:'Strata',
    installed_version:null,offered_version:'1',installation_path:'review_installation',requires_build:false,
    upstream:{ref:'new',error:null,stale:false,differs:true,checked_at_ns:Date.now()*1e6}}]};
  const client={request:async(action,payload)=>{calls.push({action,payload});if(fail){fail=false;throw Error('Lost acknowledgement');}return job;}};
  const monitor={subscribe(fn){listener=fn;fn(data);return()=>{unsubscribed++;};},refresh:async()=>{listener(data);return data;}};
  let panel;
  try {
    panel=createRuntimeUpdatePanel({client,monitor,navigate:(...route)=>navigation.push(route)});await flush();
    const boxes=all(panel.element,node=>node.tagName==='input');boxes[1].checked=true;boxes[1].listeners.change();
    button(panel.element,'Install or update selected CLIs').listeners.click();await flush();
    assert.deepEqual(calls[0].payload.component_ids,['cli.grok']);assert.equal(calls[0].payload.confirmed,true);
    button(panel.element,'Retry the same request').listeners.click();await flush();
    assert.deepEqual(calls[0],calls[1]);
    assert.match(panel.element.textContent,/several minutes/);
    assert.ok(all(panel.element,node=>node.tagName==='progress').length);
    button(panel.element,'Cancel update').listeners.click();await flush();
    assert.deepEqual(calls[2],{action:'runtime_update_cancel',payload:{job_id:job.job_id}});
    button(panel.element,'Review Strata in Models').listeners.click();assert.deepEqual(navigation,[['models','install']]);
    assert.equal(calls.length,3); // Inspection never auto-installs an upstream release.
    panel.suspend();assert.equal(unsubscribed,1);panel.resume();await flush();
  } finally {panel?.dispose();globalThis.document=previous;}
});

test('panel tells its page when a job starts and when it ends, so status rows follow it', async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const job={job_id:'runtime-update-'+'e'.repeat(40),state:'running',active:true,revision:2,message:'Downloading',created_at_ns:Date.now()*1e6};
  const value=jobs=>({check_active:false,notice:'Metadata only',entries:[],jobs:{jobs}});
  let listener,changes=0,panel;
  const monitor={subscribe(fn){listener=fn;fn(value([]));return()=>{};},refresh:async()=>value([])};
  try {
    panel=createRuntimeUpdatePanel({client:{request:async()=>job},monitor,navigate:()=>{},onJobsChanged:()=>{changes++;}});await flush();
    assert.equal(changes,0);
    listener(value([job]));assert.equal(changes,1);
    listener(value([job]));assert.equal(changes,1);
    listener(value([{...job,active:false,state:'completed'}]));assert.equal(changes,2);
  } finally {panel?.dispose();globalThis.document=previous;}
});

test('panel offers the other kept release only for a CLI that has one, and not during a job', async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const calls=[];let listener;
  const data={check_active:false,notice:'Metadata only',jobs:{jobs:[]},entries:[],cli_releases:[
    {component_id:'cli.grok',installed_version:'1.0.70',previous_version:'1.0.67'},
    {component_id:'cli.codex',installed_version:'0.166.0',previous_version:null}]};
  const client={request:async(action,payload)=>{calls.push({action,payload});return {};}};
  const monitor={subscribe(fn){listener=fn;fn(data);return()=>{};},refresh:async()=>{listener(data);return data;}};
  let panel;
  try {
    panel=createRuntimeUpdatePanel({client,monitor,navigate:()=>{}});await flush();
    assert.equal(all(panel.element,node=>node.tagName==='button'&&/^Switch /.test(node.textContent)).length,1);
    button(panel.element,'Switch Grok CLI to 1.0.67').listeners.click();await flush();
    assert.equal(calls.length,1);assert.equal(calls[0].action,'runtime_cli_switch_back');
    assert.deepEqual(calls[0].payload.component_ids,['cli.grok']);assert.equal(calls[0].payload.confirmed,true);
    data.jobs.jobs=[{job_id:'runtime-update-'+'c'.repeat(40),state:'running',active:true,revision:1,message:'Busy',created_at_ns:Date.now()*1e6}];
    listener(data);
    assert.equal(button(panel.element,'Switch Grok CLI to 1.0.67').disabled,true);
  } finally {panel?.dispose();globalThis.document=previous;}
});

test('Try again repeats only accounts whose failure can be retried', async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const calls=[];
  const job={job_id:'runtime-update-'+'a'.repeat(40),state:'failed',active:false,revision:2,
    message:'Could not switch Claude back.',created_at_ns:Date.now()*1e6,
    request:{action:'cli_switch_back',component_ids:['cli.grok','cli.claude'],operation_id:'original'},
    result:{components:[{component_id:'cli.grok',update_phase:'updated'},{component_id:'cli.claude',update_phase:'failed'}]}};
  const data={check_active:false,notice:'Metadata only',jobs:{jobs:[job]},entries:[]};
  const client={request:async(action,payload)=>{calls.push({action,payload});}};
  let listener;
  const monitor={subscribe(fn){listener=fn;fn(data);return()=>{};},refresh:async()=>data};
  let panel;
  try {
    panel=createRuntimeUpdatePanel({client,monitor,navigate:()=>{}});
    button(panel.element,'Try again').listeners.click();await flush();
    assert.equal(calls.length,1);
    const {operation_id,...payload}=calls[0].payload;
    assert.notEqual(operation_id,job.request.operation_id);
    assert.deepEqual({...calls[0],payload},{action:'runtime_cli_switch_back',
      payload:{component_ids:['cli.claude'],confirmed:true}});

    const cancelled={...job,state:'cancelled',request:{action:'cli_update',component_ids:['cli.codex','cli.grok']},
      result:{components:[{component_id:'cli.codex',update_phase:'failed'},{component_id:'cli.grok',update_phase:'cancelled'}]}};
    data.jobs.jobs=[cancelled];
    listener(data);
    button(panel.element,'Try again').listeners.click();await flush();
    assert.equal(calls[1].action,'runtime_cli_update');
    assert.deepEqual(calls[1].payload.component_ids,['cli.codex']);

    cancelled.result.components[0].detail='The worker profile has a custom config.toml that the Codex SDK cannot ignore.';
    listener(data);
    assert.equal(all(panel.element,node=>node.tagName==='button'&&node.textContent==='Try again').length,0);
  } finally {panel?.dispose();globalThis.document=previous;}
});

test('idle activation retry keeps the exact saved review and uncertain request identity', async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const calls=[];
  const review={schema_version:3,upstream_review:{review_reference:'saved-exact-version'}};
  const data={check_active:false,notice:'Metadata only',entries:[],jobs:{jobs:[{
    job_id:'runtime-update-'+'c'.repeat(40),state:'deferred',active:false,revision:2,created_at_ns:Date.now()*1e6,
    message:'Busy routes retained',request:{action:'native_install',component_id:'inference.llama-cpp.stock',
      reviewed_bundle:review,timeout_seconds:300},result:{selected_release:{activated:false}}
  }]}};
  const monitor={subscribe(fn){fn(data);return()=>{};},refresh:async()=>data};
  let panel;
  try {
    panel=createRuntimeUpdatePanel({client:{async request(action,payload){calls.push({action,payload});throw Error('Lost acknowledgement');}},monitor,navigate:()=>{}});
    await flush();button(panel.element,'Activate verified engine').listeners.click();await flush();
    assert.equal(calls[0].action,'runtime_native_install');
    assert.deepEqual(calls[0].payload.reviewed_bundle,review);
    assert.equal(calls[0].payload.timeout_seconds,300);
    assert.ok(calls[0].payload.operation_id);
    assert.equal(button(panel.element,'Activate verified engine').disabled,true);
    button(panel.element,'Retry the same request').listeners.click();await flush();
    assert.deepEqual(calls[1],calls[0]);
  } finally {panel?.dispose();globalThis.document=previous;}
});

for (const buildTimeout of [1800,7200]) test(`prepared runtime from a ${buildTimeout}s job uses its install budget and retains exact consent on retry`, async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const calls=[],digest='a'.repeat(64),review={schema_version:3,upstream_review:{review_reference:'same-exact-source'}};
  const prepared={review_sha256:'b'.repeat(64),review:{required_license_acceptances:{'runtime-notices':digest}},
    notices:[{license_id:'runtime-notices',sha256:digest,text:'Exact upstream runtime notices'}]};
  const data={check_active:false,notice:'Metadata only',entries:[],jobs:{jobs:[{
    job_id:'runtime-update-'+'d'.repeat(40),state:'deferred',active:false,revision:2,created_at_ns:Date.now()*1e6,
    message:'Review prepared runtime licenses',request:{action:'native_install',component_id:'omni.comfyui',
      reviewed_bundle:review,timeout_seconds:buildTimeout},result:{selected_release:{activated:false},prepared_pack_review:prepared}
  }]}};
  let listener,panel;
  const monitor={subscribe(fn){listener=fn;fn(data);return()=>{};},refresh:async()=>data};
  try {
    panel=createRuntimeUpdatePanel({client:{async request(action,payload){calls.push({action,payload});throw Error('Lost acknowledgement');}},monitor,navigate:()=>{}});
    await flush();
    assert.equal(all(panel.element,node=>node.tagName==='button'&&node.textContent==='Activate verified engine').length,0);
    assert.equal(button(panel.element,'Approve and install prepared runtime').disabled,true);
    const consent=all(panel.element,node=>node.tagName==='input'&&node.type==='checkbox').at(-1);
    consent.checked=true;consent.listeners.change();
    listener(data); // The periodic status refresh must preserve exact consent.
    assert.equal(button(panel.element,'Approve and install prepared runtime').disabled,false);
    button(panel.element,'Approve and install prepared runtime').listeners.click();await flush();
    assert.deepEqual(calls[0].payload.accepted_license_sha256,{'runtime-notices':digest});
    assert.equal(calls[0].payload.prepared_review_sha256,prepared.review_sha256);
    assert.deepEqual(calls[0].payload.reviewed_bundle,review);
    assert.equal(calls[0].payload.timeout_seconds,1800);
    assert.equal(button(panel.element,'Approve and install prepared runtime').disabled,true);
    button(panel.element,'Retry the same request').listeners.click();await flush();
    assert.deepEqual(calls[1],calls[0]);
  } finally {panel?.dispose();globalThis.document=previous;}
});
