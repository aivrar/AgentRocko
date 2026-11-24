import assert from 'node:assert/strict';
import test from 'node:test';
import {applyRequirementBinding} from '../../src/agent_rocko/ui/comfy-requirements-panel.js';
import {ComfyClient, ComfyClientError} from '../../src/agent_rocko/ui/comfy-client.js';

test('a reviewed binding updates exact inputs in a copy and rejects changed graphs', () => {
  const graph = {'1': {class_type:'VAELoader', inputs:{vae_name:'model.safetensors', other:42}}};
  const requirement = {category:'vae',name:'model.safetensors',references:[{node_id:'1',input_name:'vae_name',class_type:'VAELoader'}]};
  const binding = {present:true,category:'vae',name:'ar-hub/verified/model.safetensors'};
  const changed = applyRequirementBinding(graph, requirement, binding);
  assert.equal(changed['1'].inputs.vae_name,binding.name);
  assert.equal(changed['1'].inputs.other,42);
  assert.equal(graph['1'].inputs.vae_name,'model.safetensors');
  assert.throws(()=>applyRequirementBinding(changed, requirement, binding),/graph changed/);
  assert.throws(()=>applyRequirementBinding(graph, requirement, {...binding, category:'loras'}),/category/);
  assert.throws(()=>applyRequirementBinding(graph, requirement, {...binding, present:false}),/available/);
});

test('requirements reject mutation claims and mismatched instance while forwarding cancellation', async () => {
  const good = {schema_version:1,workflow_sha256:'a'.repeat(64),instance:null,execution_ready:false,live_error:null,
    nodes:[],models:[],unclassified_weight_inputs:[],blockers:[],warnings:[],inventory_available:true,inventory_has_more:false,
    effects:{downloads:false,bindings_changed:false,workflow_changed:false,loads_weights:false}};
  let response=good; const calls=[]; const controller=new AbortController();
  const client=new ComfyClient({invoke:async(path,options)=>{calls.push({path,...options}); return response;}});
  const graph={'1':{class_type:'SaveImage',inputs:{}}};
  await client.requirements(graph,{instanceId:'owned',signal:controller.signal});
  assert.deepEqual(calls[0].body,{action:'requirements',workflow:graph,instance_id:'owned'});
  assert.equal(calls[0].signal,controller.signal);
  response={...good,effects:{...good.effects,downloads:true}};
  await assert.rejects(client.requirements(graph),ComfyClientError);
  response={...good,instance:{instance_id:'other',worker_id:'comfyui.other',host:'127.0.0.1',port:8188,generation:1,dedicated:true}};
  await assert.rejects(client.requirements(graph,{instanceId:'owned'}),ComfyClientError);
});
