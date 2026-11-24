import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../../src/agent_rocko/lm_studio_sdk_worker.cjs', import.meta.url), 'utf8');
const gpu = (deviceId, name) => ({deviceId, name, totalMemoryCapacityBytes: 24 * 1024 ** 3,
  dedicatedMemoryCapacityBytes: 24 * 1024 ** 3, otherInfo: {uuid:'GPU-test', secret:'must-not-escape'}});
const engine = devices => ({name:'CUDA runtime', version:'test', engine:'llama.cpp', platform:'cuda',
  compatibility:{status:'compatible'}, hardwareSurvey:{gpuSurveyResult:{result:{code:'success'},gpuInfo:devices}},
  visibleDevicesConfig:{visibleDevices:devices.map(d=>d.deviceId),changesOrder:true}});

async function inventory(survey, {fastTimeout = false} = {}) {
  const handlers = new Map(), events = [], calls = [];
  let disposed = false, destroyed = false;
  const input = {on:(name,fn)=>handlers.set(name,fn),close:()=>handlers.get('close')?.()};
  class Client {
    constructor() {
      this.system = {listDownloadedModels:async()=>[{modelKey:'existing-model'}]};
      this.llm = this.embedding = {listLoaded:async()=>[]};
      this.runtime = {surveyHardware:async scope=>{calls.push(scope);return survey();}};
    }
    async [Symbol.asyncDispose]() {disposed=true;}
  }
  vm.runInNewContext(source, {
    require:name=>{
      if(name==='node:readline')return {createInterface:()=>input};
      if(name==='./vendor/lmstudio-sdk-2.1.0.cjs')return {LMStudioClient:Client};
      assert.fail(`unexpected module ${name}`);
    },
    process:{stdin:{destroy:()=>{destroyed=true;}},stdout:{write:value=>events.push(JSON.parse(value))}},
    URL,AbortController,Symbol,Buffer,
    setTimeout:(fn,delay)=>setTimeout(fn,fastTimeout && delay===5000?1:delay),clearTimeout,
  });
  await handlers.get('line')(JSON.stringify({operation:'inventory',endpoint:'http://127.0.0.1:1234/'}));
  assert.equal(events.length,1);
  assert.equal(events[0].event,'result',JSON.stringify(events));
  assert.equal(disposed,true);assert.equal(destroyed,true);
  assert.deepEqual(events[0].result.downloaded,[{modelKey:'existing-model'}]);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{type:'selected'}]);
  return events[0].result.hardware_survey;
}

test('SDK inventory preserves actual GPU selectors and visibility without guessing array order',async()=>{
  const result=await inventory(async()=>({status:'ok',engines:[engine([gpu(7,'3090'),gpu(2,'3060')])]}));
  assert.equal(result.state,'available');
  assert.deepEqual(result.engines[0].devices.map(d=>[d.sdk_device_id,d.name]),[[7,'3090'],[2,'3060']]);
  assert.deepEqual(result.engines[0].visible_device_ids,[7,2]);
  assert.equal(result.engines[0].changes_device_order,true);
  assert.deepEqual(result.engines[0].devices[0].identity,{uuid:'GPU-test'});
  assert.doesNotMatch(JSON.stringify(result),/must-not-escape|secret/);
});

for(const [name,survey] of [
  ['old server',async()=>{throw Error('private-detail');}],
  ['too many runtimes',async()=>({status:'ok',engines:Array.from({length:9},()=>engine([]))})],
  ['too many GPUs',async()=>({status:'ok',engines:[engine(Array.from({length:257},(_,i)=>gpu(i,'GPU')))]})],
  ['ambiguous GPU IDs',async()=>({status:'ok',engines:[engine([gpu(0,'A'),gpu(0,'B')])]})],
  ['invalid capacity',async()=>({status:'ok',engines:[engine([{...gpu(0,'GPU'),dedicatedMemoryCapacityBytes:-1}])]})],
  ['no compatible backend',async()=>({status:'noCompatibleBackends',engines:[]})],
])test(`optional hardware failure retains ordinary inventory: ${name}`,async()=>{
  const result=await inventory(survey);
  assert.equal(result.state,'unavailable');assert.deepEqual(result.engines,[]);
  assert.doesNotMatch(JSON.stringify(result),/private-detail/);
});

test('optional hardware query is time-bounded and leaves inventory usable',async()=>{
  const result=await inventory(()=>new Promise(()=>{}),{fastTimeout:true});
  assert.equal(result.state,'unavailable');
});
