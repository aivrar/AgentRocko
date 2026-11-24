import assert from "node:assert/strict";
import test from "node:test";
import {normalizeMiniMaxLoadOptions,schemaInputValue} from "../../src/agent_rocko/ui/creative-workspaces.js";

test("MiniMax guided and expert inputs retain exact explicit choices",()=>{
  const values={deviceMode:"index",gpuIndex:"1",bf16:false,cpuOffload:true,cpuMemoryMb:"16384",reserveMb:"512"};
  assert.deepEqual(normalizeMiniMaxLoadOptions(values),{device:"cuda:1",bf16:false,cpu_offload:true,cpu_memory_mb:16384,reserve_mb:512});
  assert.equal(normalizeMiniMaxLoadOptions({...values,deviceMode:"auto"}).device,undefined);
  assert.deepEqual(normalizeMiniMaxLoadOptions({expert:true,expertText:'{"bf16":false,"reserve_mb":0}'}),{bf16:false,reserve_mb:0});
  for(const expertText of ['{"device":"cpu"}','{"reserve_mb":-1}','{"cpu_offload":"false"}','{"unknown":1}']) assert.throws(()=>normalizeMiniMaxLoadOptions({expert:true,expertText}));
});

test("MiniMax automatic RAM estimate remains server-owned when precision or offload changes",()=>{
  for (const bf16 of [true,false]) for (const cpuOffload of [true,false]) {
    const request=normalizeMiniMaxLoadOptions({deviceMode:"auto",bf16,cpuOffload,cpuMemoryMb:"",reserveMb:256});
    assert.deepEqual(request,{bf16,cpu_offload:cpuOffload,reserve_mb:256});
  }
});

test("guided inner model fields serialize typed values and reject unlisted expert keys",()=>{
  const schema={type:"object",additionalProperties:false,properties:{seed:{type:"integer"},temperature:{type:"number"},language:{type:"string"}}};
  assert.deepEqual(schemaInputValue(schema,{seed:"0",temperature:"1.7",language:""}),{seed:0,temperature:1.7});
  assert.deepEqual(schemaInputValue(schema,'{"seed":-1}'),{seed:-1});
  assert.throws(()=>schemaInputValue(schema,'{"unknown":1}'));
  assert.throws(()=>schemaInputValue(schema,{seed:"1.5"}));
});
