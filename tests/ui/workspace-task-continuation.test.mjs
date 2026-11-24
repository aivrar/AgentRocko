import assert from 'node:assert/strict';
import test from 'node:test';
import {copyWorkspaceTaskDraft, workspaceTaskFromDraft, createWorkspaceTaskPermissions}
  from '../../src/agent_rocko/ui/workspace-task-permissions.js';

class Node {
  constructor(tag) { Object.assign(this, {tag, children:[], listeners:{}, attributes:{}, value:'', _text:''}); }
  set textContent(value) { this._text=value; this.children=[]; }
  get textContent() { return this._text+this.children.map(n=>n.textContent).join(''); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(k,v) { this.attributes[k]=v; }
  addEventListener(k,v) { this.listeners[k]=v; }
}
const findAll=(root,p)=>[...(p(root)?[root]:[]),...root.children.flatMap(n=>findAll(n,p))];
const button=(root,text)=>findAll(root,n=>n.tag==='button'&&n.textContent===text)[0];
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('deletion requires an explicit subset and legacy edit drafts stay unchanged',()=>{
  const draft={enabled:true,experimentId:'copy',paths:'old.py\nnew.py',maxWrites:'1',maxRuns:'0',commands:[]};
  assert.equal(Object.hasOwn(workspaceTaskFromDraft(copyWorkspaceTaskDraft(draft)),'deletable_paths'),false);
  const allowed={...draft,deletablePaths:'old.py'};
  assert.deepEqual(workspaceTaskFromDraft(copyWorkspaceTaskDraft(allowed)).deletable_paths,['old.py']);
  for(const text of ['other.py','old.py\nold.py']) assert.throws(()=>workspaceTaskFromDraft({...draft,deletablePaths:text}),/also be listed/);
});

test('continuation carries one exact reference and cannot smuggle fresh limits or paths',()=>{
  const draft={enabled:true,continueRequestId:'original-request'};
  assert.deepEqual(workspaceTaskFromDraft(copyWorkspaceTaskDraft(draft)),{continue_request_id:'original-request'});
  for(const bad of [{...draft,maxWrites:'32'},{...draft,paths:'other.py'},
    {...draft,continueRequestId:''},{...draft,continueRequestId:'x'.repeat(129)}]) {
    assert.throws(()=>copyWorkspaceTaskDraft(bad),/saved workspace permission/);
    assert.throws(()=>workspaceTaskFromDraft(bad),/saved workspace permission/);
  }
  assert.equal(workspaceTaskFromDraft({...draft,enabled:false}),null);
});

test('panel offers only usable original grants and clears selection after sending',async()=>{
  const original=globalThis.document;
  globalThis.document={createElement:tag=>new Node(tag),createTextNode:text=>{
    const n=new Node('text');n.textContent=text;return n;
  }};
  let state={workspaceTaskDraft:null,workspaceTaskDraftError:null,isolatedBuildDraft:null,
    sendAllowed:true,phase:'ready',turns:[]};
  const options={experiment_id:'copy',editable_paths:['task.py'],commands:[],max_writes:3,max_runs:0};
  const grant={request_id:'original',state:'active',options,expires_at_ms:2000000000000,writes_used:1,runs_used:0};
  let panel;
  const client={state:()=>state,setWorkspaceTaskDraft(_handle,draft){
    state={...state,workspaceTaskDraft:copyWorkspaceTaskDraft(draft)}; panel.update(state);
  },async workspaceTaskStatus(){return {experiment_id:'copy',grants:[grant,
    {...grant,request_id:'expired',state:'expired'}, {...grant,request_id:'pending',state:'pending_message'},
    {...grant,request_id:'spent',writes_used:3},
    {...grant,request_id:'other',options:{...options,experiment_id:'other-copy'}}],next_before_sequence:null};}};
  try {
    panel=createWorkspaceTaskPermissions({client,handle:{}});
    panel.element.open=true;panel.element.listeners.toggle();await flush();
    const choices=findAll(panel.element,n=>n.tag==='button'&&n.textContent==='Use remaining permission for next message');
    assert.equal(choices.length,1);assert.equal(choices[0].disabled,false);
    choices[0].listeners.click();
    assert.deepEqual(workspaceTaskFromDraft(state.workspaceTaskDraft),{continue_request_id:'original'});
    assert.match(panel.element.textContent,/attempt counts and expiry stay shared/);
    state={...state,workspaceTaskDraft:null,sendAllowed:false,phase:'streaming'};panel.update(state);
    assert.equal(choices[0].disabled,true);
    assert.equal(button(panel.element,'Use new permission instead').hidden,true);
    assert.equal(state.workspaceTaskDraft,null);
  } finally {globalThis.document=original;}
});
