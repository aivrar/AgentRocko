import test from 'node:test';
import assert from 'node:assert/strict';
import {createNewAgentDialog} from '../../src/agent_rocko/ui/new-agent-dialog.js';
class Element {
  constructor(tag){Object.assign(this,{tag,children:[],listeners:{},attributes:{},isConnected:true,value:''});}
  append(...nodes){this.children.push(...nodes);}
  setAttribute(k,v){this.attributes[k]=v;}
  addEventListener(k,v){this.listeners[k]=v;}
  showModal(){}
  remove(){this.isConnected=false;}
  focus(){}
}
const find=(node,predicate)=>predicate(node)?node:node.children.map(c=>find(c,predicate)).find(Boolean);
for (const master of [true,false]) test(master?'Rocko accepts its implicit-all authority':'A child still obeys explicit capability subsets',async()=>{
  const old=globalThis.document,body=new Element('body');globalThis.document={body,createElement:t=>new Element(t)};
  const calls=[];
  const profile={profile_id:'coordinator',template:{name:'Coordinator',objective:'Coordinate a small task.',
    capsule_kind:'sub_orchestrator',project_ids:[],capability_ids:['orchestrators.manage'],
    can_create_children:true,max_descendant_depth:1,model_route_ref:'model-route:worker'}};
  const client={agentProfiles:async()=>({profiles:[profile],default_profile_id:'coordinator'}),
    manageOrchestrator:async request=>{calls.push(request);return {};}};
  const dialog=createNewAgentDialog({client,makeIdentity:p=>p+'-audit',onCreated:()=>{},reportError:()=>{},
    invoke:async path=>path.includes('model_selection')?{routes:[{route_ref:'model-route:worker',model:'sol',provider_id:'codex'}]}:
      {capsule:{capsule_id:'rocko',capsule_kind:master?'master_orchestrator':'sub_orchestrator',can_create_children:true,max_descendant_depth:3,project_ids:[],capability_ids:[]}}});
  try {
    await dialog.open('rocko','Rocko');
    await find(body,n=>n.tag==='form').listeners.submit({preventDefault(){}});
    assert.equal(calls.length,master?2:0,'Only the canonical master has implicit-all authority');
  } finally {dialog.dispose();globalThis.document=old;}
});
