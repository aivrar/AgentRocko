import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import {normalizePlacement,renderComfyPlacement} from "../../src/agent_rocko/ui/comfy-placement.js";
import {ComfyClient, ComfyClientError} from "../../src/agent_rocko/ui/comfy-client.js";

test('workflow placement shows GPU names while keeping exact IDs in its generated policy',t=>{
  class Node {
    constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.style={};}
    append(...nodes){this.children.push(...nodes);}
    prepend(node){this.children.unshift(node);}
    setAttribute(key,value){this[key]=value;}
    addEventListener(key,callback){this.listeners[key]=callback;}
  }
  const before=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};t.after(()=>{globalThis.document=before;});
  let changed;
  const policy=normalizePlacement({mode:'single',eligible_devices:['GPU-a'],primary_device:'GPU-a'});
  const root=renderComfyPlacement({policy,devices:['GPU-a','GPU-b'],deviceNames:[{id:'GPU-a',name:'RTX 3090'},{id:'GPU-b',name:'RTX 3060'}],onChange:value=>{changed=value;}});
  const find=(node,predicate)=>predicate(node)?node:node.children.map(child=>find(child,predicate)).find(Boolean);
  const primary=find(root,node=>node['aria-label']==='Primary GPU');
  assert.equal(primary.children.find(option=>option.value==='GPU-b').textContent,'RTX 3060');
  primary.value='GPU-b';primary.listeners.change();assert.equal(changed.primary_device,'GPU-b');
  const checkbox=find(root,node=>node['aria-label']==='RTX 3060');checkbox.checked=true;checkbox.listeners.change();
  assert.deepEqual(changed.eligible_devices,['GPU-a','GPU-b']);
});

test("placement rejects ambiguous inputs and validates worker and effect truth", async () => {
  for (const policy of [{mode:"guess"}, {reserve_mb: 0.5}, {reserve_mb:true}, {allow_cpu:"false"}, {eligible_devices:["GPU-a","GPU-a"]}, {unexpected:1}]) assert.throws(() => normalizePlacement(policy));
  const policy = normalizePlacement({mode:"manual", overrides:{"1:model":"GPU-a"}, reserve_mb:0});
  const plan = {status:"ready",valid:true,policy,instance_id:"comfyui.fixture",devices:[],components:[],unassigned_component_ids:[],warnings:[],blockers:[],summary:{},worker_generation:1,loads_weights:false,budget_authority:"owned_worker_h2_and_current_free_memory",workflow_sha256:"a".repeat(64)};
  const calls = []; let response = plan;
  const client = new ComfyClient({invoke:async (_path, {body}) => {calls.push(body); return response;}});
  const graph = {"1":{class_type:"UNETLoader",inputs:{unet_name:"model.safetensors"}}};
  assert.equal((await client.placement(graph, policy, {instanceId:"comfyui.fixture"})).valid,true);
  assert.deepEqual(calls[0].policy,policy);
  for (const change of [{instance_id:"other"},{loads_weights:true},{valid:false},{policy:{...policy,reserve_mb:1}}]) {
    response = {...plan,...change};
    await assert.rejects(client.placement(graph,policy,{instanceId:"comfyui.fixture"}),ComfyClientError);
  }
});

test("saved workflow policy is sent and returned without changing legacy records", async () => {
  const saved = JSON.parse(readFileSync(new URL("./fixtures/comfy-catalog-save-response.json",import.meta.url)));
  const policy = normalizePlacement({mode:"single", reserve_mb:0});
  let request;
  const client = new ComfyClient({invoke:async (_path,{body}) => {request=body;return {...saved,placement_policy:policy};}});
  const result = await client.catalogSave({workflowId:saved.workflow_id,name:saved.name,description:saved.description,tags:saved.tags,workflow:{"1":{class_type:"SaveImage",inputs:{}}},idempotencyKey:"placement-save",placementPolicy:policy});
  assert.deepEqual(request.placement_policy,policy);
  assert.deepEqual(result.placement_policy,policy);
});
