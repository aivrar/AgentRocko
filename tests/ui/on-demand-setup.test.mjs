import test from 'node:test';
import assert from 'node:assert/strict';
import {createOnDemandSetup} from '../../src/agent_rocko/ui/on-demand-setup.js';

class Element {
  constructor(tag){Object.assign(this,{tag,children:[],listeners:{},attributes:{},isConnected:true,value:'',checked:false});}
  append(...nodes){this.children.push(...nodes);}
  setAttribute(k,v){this.attributes[k]=v;}
  addEventListener(k,v){this.listeners[k]=v;}
  replaceChildren(){this.children=[];}
  dispatchEvent(){}
}
const find=(node,predicate)=>predicate(node)?node:node.children.map(c=>find(c,predicate)).find(Boolean);

test('a name edited during review cannot enable a setup under the old invisible name',async()=>{
  let resolvePlan;const gate=new Promise(resolve=>resolvePlan=resolve),saves=[];
  const recipe={backend:'lmstudio',model_key:'local-model',config:{contextLength:8192,gpu:{ratio:'off'}},resources:{ram_bytes:1048576}};
  const previous=globalThis.CustomEvent;globalThis.CustomEvent??=class {constructor(type,options){this.type=type;this.detail=options?.detail;}};
  try {
    const root=createOnDemandSetup({documentRef:{createElement:t=>new Element(t)},getRecipe:()=>recipe,
      makeIdentity:()=> 'audit-command',invoke:async(path,{body})=>{
        if(body.action==='on_demand.plan'){await gate;return {name:body.name,recipe:body.recipe,reviewed_sha256:'a'.repeat(64),notice:'Reviewed'};}
        if(body.action==='on_demand.list')return {revision:0,setups:[]};
        if(body.action==='on_demand.save'){saves.push(body);return {route_ref:'saved'};}
        throw Error('Unexpected action');
      }});
    const name=find(root,n=>n.attributes['aria-label']==='On-demand setup name');name.value='Old name';
    const review=find(root,n=>n.textContent==='Review on-demand setup');
    const running=review.listeners.click();
    name.value='New name';name.listeners.input();resolvePlan();await running;
    const checkbox=find(root,n=>n.type==='checkbox');checkbox.checked=true;checkbox.listeners.change();
    await find(root,n=>n.textContent==='Enable loading when needed').listeners.click();
    assert.equal(saves.length,0,'Changed review inputs should require a new review; current code saves '+saves[0]?.name);
  } finally {globalThis.CustomEvent=previous;}
});
