import test from 'node:test';
import assert from 'node:assert/strict';
import {createNewAgentDialog} from '../../src/agent_rocko/ui/new-agent-dialog.js';
import {GovernanceClient} from '../../src/agent_rocko/ui/governance-client.js';

class Element {
  constructor(tag){Object.assign(this,{tag,children:[],listeners:{},attributes:{},isConnected:true,value:''});}
  append(...nodes){this.children.push(...nodes);}
  setAttribute(k,v){this.attributes[k]=v;}
  addEventListener(k,v){this.listeners[k]=v;}
  showModal(){this.open=true;}
  remove(){this.isConnected=false;}
  focus(){}
}
const find=(node,predicate)=>predicate(node)?node:node.children.map(child=>find(child,predicate)).find(Boolean);
function fixture(){
  const previous=globalThis.document,body=new Element('body');globalThis.document={body,createElement:t=>new Element(t)};
  const calls=[],opened=[],errors=[];let sequence=0,failGrant=true;
  const parent={capsule_id:'rocko',can_create_children:true,max_descendant_depth:3,project_ids:['project'],capability_ids:['tools']};
  const canonical=new GovernanceClient({invoke:async(path,{body:value})=>{calls.push(value);if(value.action==='grant'&&failGrant)throw Error('Reply lost');return {};}});
  const client={agentProfiles:async()=>({profiles:[],default_profile_id:null}),modelRoutes:async()=>({routes:[{route_ref:'endpoint:one',model:'one',provider_id:'provider'}]}),
    manageOrchestrator:value=>canonical.manageOrchestrator(value)};
  const api=createNewAgentDialog({invoke:async path=>path.includes('model_selection')?{routes:[{route_ref:'endpoint:one',model:'one',provider_id:'provider'}]}:{capsule:parent},client,makeIdentity:prefix=>prefix+'-'+(++sequence),
    onCreated:identity=>opened.push(identity),reportError:(...args)=>errors.push(args)});
  return {api,calls,opened,errors,parent,node:predicate=>find(body.children.at(-1),predicate),setFail:v=>{failGrant=v;},
    close(){api.dispose();globalThis.document=previous;}};
}

test('opening New agent is read only; fresh chat and explicit operator access use canonical actions',async()=>{
  const f=fixture();try{
    await f.api.open('rocko','Rocko');assert.equal(f.calls.length,0);f.setFail(false);
    f.node(n=>n.attributes['aria-label']==='Name').value='Research';
    f.node(n=>n.attributes['aria-label']==='Model').value='endpoint:one';
    await f.node(n=>n.tag==='form').listeners.submit({preventDefault(){}});
    assert.equal(f.calls.length,2);const [creation,grant]=f.calls;
    assert.deepEqual(creation.conversation,{mode:'fresh'});assert.equal(creation.model_route_ref,'endpoint:one');
    assert.equal(creation.parent_capsule_id,'rocko');assert.deepEqual(creation.capability_ids,['tools']);
    assert.equal(creation.share_with_creator,true);assert.equal(grant.subject_capsule_id,creation.capsule_id);
    assert.deepEqual(grant.permissions,['publish_content']);assert.equal(grant.grantee_id,'user');
    assert.equal(f.opened[0].capsule_id,creation.capsule_id);
  }finally{f.close();}
});

test('lost sharing reply retains exact creation and grant IDs rather than duplicating an agent',async()=>{
  const f=fixture();try{
    await f.api.open('rocko','Rocko');f.node(n=>n.attributes['aria-label']==='Name').value='Research';
    const submit=()=>f.node(n=>n.tag==='form').listeners.submit({preventDefault(){}});
    await submit();assert.equal(f.opened.length,0);const original=structuredClone(f.calls);
    f.setFail(false);await submit();assert.deepEqual(f.calls.slice(2),original);assert.equal(f.opened.length,1);
  }finally{f.close();}
});

test('a parent without delegation permission cannot create or grant anything',async()=>{
  const f=fixture();try{
    f.parent.can_create_children=false;await f.api.open('rocko','Rocko');
    assert.equal(f.node(n=>n.textContent==='Create and open chat').disabled,true);assert.equal(f.calls.length,0);
  }finally{f.close();}
});
