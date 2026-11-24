import test from "node:test";
import assert from "node:assert/strict";
import {creatorProductionPlan, createCreatorProductionPanel} from "../../src/agent_rocko/ui/creator-production-panel.js";
import {VMEClient} from "../../src/agent_rocko/ui/vme-client.js";

const selector = {kind:"named",name:"Existing film"};
const saved = {selector,revision:3};
const project = {schema:"vme.project",version:1,revision:3,name:selector.name,updated_at:"2026-10-08T20:00:00+00:00",
  output:{width:640,height:360,fps:30,filename:"film.mp4"},media_bin:[],
  timeline:{render_contract:"vme.render-contract/2",tracks:[{track:0,type:"video",name:"Video"}],clips:[],transitions:[],transition_pairs:[]}};

test("saved project plans never call the builder or read Speech overrides",()=>{
  const unused=()=>{throw new Error("Builder must not run");};
  const state={projectSource:"saved",savedProject:saved,savedProjectName:selector.name,advanced:"invalid JSON",sourceRenderId:" saved-render "};
  assert.deepEqual(creatorProductionPlan(unused,unused,state),{source_project:selector,expected_revision:3,render:true,timeout_seconds:1800,source_render_operation_id:"saved-render"});
  for(const patch of [{savedProject:null},{savedProjectName:"Another film"}])
    assert.throws(()=>creatorProductionPlan(unused,unused,{...state,...patch}),/Load the saved project's current revision/);
});

test("client passes exact saved revision and refuses mixed or stale-shaped plans before dispatch",async()=>{
  const calls=[];
  const client=new VMEClient({invoke:async(path,options)=>{calls.push(options.body);return {provider_calls:false,starts_process:false,review_required:true,warnings:[],document:project};}});
  const plan={source_project:selector,expected_revision:3,render:true,source_render_operation_id:"saved-render"};
  await client.productionAction({action:"preview",plan});
  assert.deepEqual(calls,[{action:"preview",plan}]);
  for(const patch of [{production:{shots:[]}},{expected_revision:0},{source_project:{kind:"current"}},
    {render:"true"},{timeout_seconds:7201},{source_render_operation_id:"../escape"}])
    await assert.rejects(client.productionAction({action:"preview",plan:{...plan,...patch}}));
  assert.equal(calls.length,1);
});

class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.events={};this.textContent="";}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(name,value){this[name]=value;}
  addEventListener(name,fn){this.events[name]=fn;}
  querySelectorAll(){return [];}
}
const flatten=node=>[node,...node.children.flatMap(flatten)];
const settle=()=>new Promise(resolve=>setImmediate(resolve));

test("panel loads an exact saved revision, previews it, then starts the same plan",async()=>{
  const before=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const state={projectSource:"saved",savedProjectName:selector.name};const calls=[];
  const panel=createCreatorProductionPanel({client:{loadProject:async value=>{assert.deepEqual(value,selector);return saved;},
    productionAction:async request=>{calls.push(structuredClone(request));return request.action==="preview"?{warnings:[]}:
      {production_id:"production-test",project:selector,active:false,state:"paused",stage:"project",receipts:{}};}},
    speechClient:{},getProduction:()=>{throw new Error("No builder");},getName:()=>"Unused",state,
    makeIdentity:()=>"production-test",openProject:()=>{}});
  const click=async label=>{const button=flatten(panel.element).find(x=>x.tagName==="button"&&x.textContent===label);assert.ok(button,label);button.events.click();await settle();};
  try {
    assert.equal(flatten(panel.element).some(x=>x.textContent==="Load Speech options"),false);
    await click("Load saved project revision");assert.equal(state.savedProject.revision,3);
    await click("Review workflow");await click("Start production");
    assert.deepEqual(calls.map(x=>x.action),["preview","start"]);
    assert.deepEqual(calls[0].plan,calls[1].plan);assert.equal(calls[1].plan.expected_revision,3);
  } finally {panel.dispose();globalThis.document=before;}
});
