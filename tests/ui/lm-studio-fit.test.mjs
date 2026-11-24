import assert from 'node:assert/strict';
import test from 'node:test';
import {createRequire} from 'node:module';
const {fitContext}=createRequire(import.meta.url)('../../src/agent_rocko/lm_studio_fit.cjs');
const model={format:'gguf',maxContextLength:32768};
const MIB=1024**2;
const resources={ram_bytes:100000*MIB,vram_bytes_by_device:{}};
const config={contextLength:8192,gpu:{ratio:'off'},maxParallelPredictions:2};
const estimate=async c=>({passesGuardrails:true,memory:{confidence:'high',modelBytes:1000*MIB,totalBytes:(1000+c.contextLength*10)*MIB,totalVramBytes:0}});

test('fitting finds the largest tested context with margin, preserves parallelism and never loads',async()=>{
  const result=await fitContext({model,resources:{...resources,ram_bytes:50000*MIB},config,estimate});
  assert.equal(result.config.contextLength,4352);
  assert.equal(result.config.maxParallelPredictions,2);
  assert.equal(result.config.offloadKVCacheToGpu,false);
  assert.ok(result.estimates<=16);
  const low=await fitContext({model,resources:{...resources,ram_bytes:50000*MIB},config,
    estimate:async c=>({...await estimate(c),memory:{...(await estimate(c)).memory,confidence:'low'}})});
  assert.ok(low.config.contextLength<result.config.contextLength);assert.equal(low.safety_margin,1.25);
});

test('guardrail rejection and unsupported zero estimates refuse safely',async()=>{
  await assert.rejects(fitContext({model,resources,config,estimate:async c=>({...await estimate(c),passesGuardrails:false})}),/512 tokens/);
  await assert.rejects(fitContext({model,resources,config,estimate:async()=>({passesGuardrails:true,memory:{confidence:'low',totalBytes:0,totalVramBytes:0,modelBytes:0}})}),/unavailable memory estimate/);
  await assert.rejects(fitContext({model,resources,config,estimate:async c=>({...await estimate(c),memory:{...(await estimate(c)).memory,totalVramBytes:100}})}),/reports GPU memory for this CPU-only setup/);
});

test('GPU fitting matches stable UUIDs, excludes other cards and refuses split or ambiguous maps',async()=>{
  const id='GPU-00112233-4455-6677-8899-aabbccddeeff';
  const survey={state:'available',engines:[{changes_device_order:false,visible_device_ids:[5,7],devices:[
    {sdk_device_id:5,total_memory_bytes:100000,dedicated_memory_bytes:100000,identity:{deviceUUID:id.slice(4).replaceAll('-','')}},
    {sdk_device_id:7,total_memory_bytes:100000,dedicated_memory_bytes:100000,identity:{deviceUUID:'other'}}]}]};
  const options={model,resources:{...resources,vram_bytes_by_device:{[id]:100000*MIB}},config:{...config,gpu:{ratio:'max'}},survey,
    estimate:async c=>({...await estimate(c),memory:{...(await estimate(c)).memory,totalVramBytes:(1000+c.contextLength)*MIB}})};
  const result=await fitContext(options);
  assert.equal(result.config.gpu.mainGpu,5);assert.deepEqual(result.config.gpu.disabledGpus,[7]);
  assert.ok(result.resources.vram_bytes_by_device[id]<options.resources.vram_bytes_by_device[id],'Context-capped fits reserve the estimate, not all available memory');
  assert.equal(result.resources.vram_bytes_by_device[id],Math.ceil(result.estimate.memory.totalVramBytes*1.1/MIB)*MIB);
  await assert.rejects(fitContext({...options,resources:{...options.resources,vram_bytes_by_device:{[id]:100000,other:100000}}}),/one GPU budget/);
  await assert.rejects(fitContext({...options,survey:{...survey,engines:[{...survey.engines[0],changes_device_order:true}]}}),/Reordered/);
  await assert.rejects(fitContext({...options,resources:{...resources,vram_bytes_by_device:{unknown:100000}}}),/stable identity/);
});
