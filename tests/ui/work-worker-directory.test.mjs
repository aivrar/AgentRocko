import assert from 'node:assert/strict';
import test from 'node:test';
import {createWorkOperationsWorkspaceRenderers} from '../../src/agent_rocko/ui/work-operations-workspaces.js';

test('worker directory filters only clean stopped entries and pages with the exact server cursor',async t=>{
  class Node {
    constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.hidden=false;this.text='';}
    set textContent(value){this.text=String(value);this.children=[];}
    get textContent(){return this.text+this.children.map(n=>n.textContent).join('');}
    append(...children){this.children.push(...children);}
    replaceChildren(...children){this.children=children;}
    addEventListener(key,callback){this.listeners[key]=callback;}
    setAttribute(){}
  }
  const prior=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  t.after(()=>{globalThis.document=prior;});
  const target=new Node('main'),calls=[],errors=[];
  const noop=async()=>({});
  const row=(id,extra={})=>({component_id:'comfyui.'+id,worker_id:id,state:'stopped',has_failure:false,cleanup_verified:true,updated_at_ns:1,...extra});
  const readSupplemental=async(provider,options)=>{
    calls.push({provider,after:options.afterItemId});
    return {section:{items:options.afterItemId?[row('second')]:[row('first'),row('needs-cleanup',{cleanup_verified:false})],
      provider_id:provider,health:{freshness:'fresh',completeness:'partial'},
      page:{after_item_id:options.afterItemId,next_item_id:options.afterItemId?'second':'cursor-first',has_more:!options.afterItemId}}};
  };
  const renderers=createWorkOperationsWorkspaceRenderers({panel:()=>target,
    applicationClient:{invoke:noop},operationsClient:{readSupplemental,readHostResources:noop,readLogs:noop,searchLogs:noop},
    componentsClient:{firstRun:async()=>({offers:[{id:'omni.comfyui',display_name:'ComfyUI'}]}),state:noop,updates:noop},
    apiClient:{discover:noop},governanceClient:Object.fromEntries(['selfModel','implementationStatus','selfBuildStatus','searchImplementation','qualifiedSkills','donorFeatureDispositions','selfBuild'].map(key=>[key,noop])),
    makeIdentity:()=> 'worker-test',reportError:(context,error)=>errors.push(error)});
  const find=(node,predicate)=>predicate(node)?node:node.children.map(child=>find(child,predicate)).find(Boolean);
  const button=label=>find(target,node=>node.tag==='button'&&node.textContent===label);
  const lifecycle=renderers.workers();t.after(()=>lifecycle.dispose());
  await new Promise(resolve=>setImmediate(resolve));
  const first=find(target,node=>node.title==='Worker ID: first');
  const cleanup=find(target,node=>node.title==='Worker ID: needs-cleanup');
  assert.equal(first.hidden,true);assert.equal(cleanup.hidden,false,'cleanup problems stay visible');
  const filter=find(target,node=>node.tag==='input'&&node.type==='checkbox');
  filter.checked=true;filter.listeners.change();assert.equal(first.hidden,false);
  button('Next page').listeners.click();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls,[{provider:'private-workers',after:null},{provider:'private-workers',after:'cursor-first'}]);
  assert.equal(button('Next page').disabled,true);
  assert.equal(find(target,node=>node.title==='Worker ID: second').hidden,false,'filter choice survives a page change');
  button('First page').listeners.click();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.at(-1).after,null);assert.deepEqual(errors,[]);
});
