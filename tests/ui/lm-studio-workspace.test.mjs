import assert from 'node:assert/strict';
import test from 'node:test';
import { createLMStudioRenderer } from '../../src/agent_rocko/ui/lm-studio-workspace.js';

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parentNode = null;
    this.listeners = new Map(); this.attributes = new Map(); this._text = ''; this._value = undefined;
    this.disabled = false; this.hidden = false; this.checked = false;
  }
  append(...items) {
    for (const item of items) {
      if (item.parentNode) item.parentNode.children.splice(item.parentNode.children.indexOf(item), 1);
      item.parentNode = this; this.children.push(item);
    }
  }
  replaceChildren(...items) { for (const child of this.children) child.parentNode = null; this.children = []; this._text = ''; this.append(...items); }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set value(value) { this._value = String(value); }
  get value() { return this._value ?? (this.tagName === 'SELECT' ? this.children[0]?.value ?? '' : ''); }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  addEventListener(type, fn) { const previous=this.listeners.get(type); this.listeners.set(type,previous ? (...args)=>{previous(...args);return fn(...args);} : fn); }
}
const all = node => [node, ...node.children.flatMap(all)];
const settle = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };

test('LM Studio preserves idle settings and builds typed parallel, batch and template controls', async () => {
  const root = new Node('main'), calls = [];
  const options = { available: true, context_fit_available:true, sdk_version: '2.1.0', config_schema: { properties: {
    contextLength: { type: 'integer', minimum: 512, maximum: 2097152 },
    maxParallelPredictions: { type: 'integer', minimum: 1, maximum: 64 },
    useUnifiedKvCache: { type: 'boolean' },
    physicalBatchSize: { type: 'integer', minimum: 1, maximum: 65536 },
    autoFit: { type: 'boolean' }, speculativeDraftMtp: { type: 'boolean' }, speculativeDraftSimple: { type: 'boolean' },
    speculativeDraftModel: { type: 'string', maxLength: 512 },
    promptTemplate: { type: 'object', properties: {
      type: { enum: ['jinja'] }, jinjaPromptTemplate: { type: 'object', properties: { template: { type: 'string' } } }
    } },
    engineConfigFileContents:{type:'string'}, engineCwd:{type:'string'}, tryMmap:{type:'boolean'}, mlxDiskCache:{type:'boolean'},
    mlxKvCacheQuantization:{anyOf:[{enum:[false]},{type:'object',properties:{enabled:{type:'boolean'},bits:{enum:[8,6,4,3,2]},groupSize:{enum:[32,64,128]},quantizedStart:{type:'integer',minimum:0,maximum:2097152}}}]},
    gpu: { type: 'object', properties: { ratio: { anyOf: [{ type: 'number' }] }, mainGpu:{type:'integer',minimum:0,maximum:1024}, splitStrategy:{enum:['evenly','favorMainGpu']}, disabledGpus:{type:'array',items:{type:'integer'}} } }
  } }, unsupported_options: {}, resource_budget: { total: { vram_bytes_by_device: {'GPU-test-one':8*1024**3,'GPU-test-two':24*1024**3} } } };
  const client = { invoke: async (_path, { body }) => {
    if (_path==='/resources?action=hardware') return {schema_version:1,host:{state:'unavailable',freshness:'unknown'},gpu:{state:'available',source:'nvidia-smi',scope:'visible_nvidia_devices',observed_at_ns:1,reason:null,
      devices:[{id:'GPU-test-one',name:'GPU One',vram_total_bytes:8*1024**3,vram_free_bytes:6*1024**3},{id:'GPU-test-two',name:'GPU Two',vram_total_bytes:24*1024**3,vram_free_bytes:22*1024**3}]}};
    if (body.action === 'lmstudio.options') return options;
    if (body.action === 'lmstudio.status') return { instances: [] };
    if (body.action === 'lmstudio.fit') { calls.push(structuredClone(body));return {config:{...body.config,contextLength:4096},
      resources:body.resources,estimate:{memory:{confidence:'high'}},safety_margin:1.1}; }
    if (body.action === 'lmstudio.inventory') return { downloaded: [{ modelKey: 'small-model', type: 'llm',format:'gguf' },{modelKey:'mlx-model',type:'llm',format:'safetensors'},{modelKey:'vllm-model',type:'llm',format:'torch_safetensors'},{modelKey:'future-model',type:'llm',format:'future'}],
      hardware_survey: {state:'available',engines:[{name:'CUDA',version:'test',platform:'cuda',
        devices:[{sdk_device_id:5,name:'GPU One',dedicated_memory_bytes:8*1024**3},{sdk_device_id:12,name:'GPU Two',dedicated_memory_bytes:24*1024**3}]}]} };
    if (body.action === 'lmstudio.load') { calls.push(structuredClone(body)); return { instance: { state: 'ready' } }; }
    assert.fail(`unexpected ${body.action}`);
  } };
  let sequence = 0;
  const mount = createLMStudioRenderer({ panel: () => root, applicationClient: client,
    makeIdentity: prefix => `${prefix}:${++sequence}`, documentRef: { createElement: tag => new Node(tag) } })();
  const field = title => {
    const label = all(root).find(node => ['LABEL','DIV'].includes(node.tagName) && node.children[0]?.textContent === title);
    assert.ok(label, title);
    return label.children.find(node => ['INPUT', 'SELECT', 'TEXTAREA','FIELDSET'].includes(node.tagName));
  };
  const click = async title => {
    const node = all(root).find(item => item.tagName === 'BUTTON' && item.textContent === title);
    assert.ok(node, title); assert.equal(node.disabled, false);
    await node.listeners.get('click')(); await settle();
  };
  const confirm = () => {
    const node = field('Use these settings and resource reservations'); node.checked = true; node.listeners.get('change')();
  };
  try {
    await settle(); await click('Find models');
    assert.match(root.textContent, /SDK GPU 5: GPU One \(8.0 GiB\)/);
    const model = field('Downloaded model'); model.value = 'small-model'; await model.listeners.get('change')();
    assert.equal(field('Context length').value,'16384','the default context length is 16,384');
    await click('Fit context to memory');
    assert.equal(field('Context length').value,'4096');
    assert.equal(field('Use these settings and resource reservations').checked,false);
    assert.equal(calls.length,1);assert.equal(calls.pop().action,'lmstudio.fit','Fitting must not load');
    const mode = field('Automatic unload'), seconds = field('Unload after idle (seconds)');
    assert.equal(mode.value, 'idle'); assert.equal(seconds.value, '600');
    assert.equal(field('Concurrent predictions').value, '1');
    assert.equal(field('GPU One memory budget (MiB)').title,'Agent Rocko resource ID: GPU-test-one');
    assert.ok(field('Main GPU (LM Studio ID)').children.some(n=>n.value==='12'&&n.textContent.includes('GPU Two')));
    field('Main GPU (LM Studio ID)').value='12';field('GPU split').value='"evenly"';
    const cards=field('GPUs allowed for this load').children.map(label=>label.children[0]);
    assert.deepEqual(cards.map(card=>card.value),['5','12']);
    cards[0].checked=false;cards[0].listeners.get('change')();
    assert.doesNotMatch(root.textContent,/MLX disk cache|Engine configuration file contents/,'GGUF must not show other engines\' controls');
    field('Concurrent predictions').value = '2';
    field('Shared KV cache').value = 'true';
    field('Physical batch').value = '128';
    assert.equal(field('Automatic resource fitting').disabled, true);
    assert.equal(field('Automatic resource fitting').value, 'false');
    assert.equal(field('Draft model').disabled, true);
    field('Use a separate draft model').value = 'true'; field('Use a separate draft model').listeners.get('change')();
    assert.equal(field('Draft model').disabled, false);
    assert.equal(field('Use built-in drafts (MTP)').disabled, true);
    field('Draft model').value = 'draft-model';
    assert.equal(field('Template type').parentNode.hidden, true);
    field('Jinja template settings').value = '{{ messages }}';
    seconds.value = '42'; confirm();
    mode.value = 'manual'; mode.listeners.get('change')();
    assert.equal(field('Use these settings and resource reservations').checked, false);
    assert.equal(seconds.parentNode.hidden, true);
    assert.match(root.textContent, /Manual unload and Agent Rocko shutdown still release it/);
    confirm(); await click('Load model');
    assert.equal(calls[0].ttl_seconds, 0);
    assert.equal(calls[0].config.maxParallelPredictions, 2);
    assert.equal(calls[0].config.useUnifiedKvCache, true);
    assert.equal(calls[0].config.physicalBatchSize, 128);
    assert.equal(calls[0].config.speculativeDraftModel, 'draft-model');
    assert.equal(calls[0].config.gpu.mainGpu,12);assert.equal(calls[0].config.gpu.splitStrategy,'evenly');
    assert.deepEqual(calls[0].config.gpu.disabledGpus,[5],'uses SDK IDs, not AR UUIDs or array positions');
    assert.deepEqual(calls[0].config.promptTemplate, { type: 'jinja', jinjaPromptTemplate: { template: '{{ messages }}' } });
    mode.value = 'idle'; mode.listeners.get('change')();
    assert.equal(seconds.value, '42'); assert.equal(seconds.parentNode.hidden, false);
    confirm(); await click('Load model');
    assert.equal(calls[1].ttl_seconds, 42);
    for (const invalid of ['', '0', '604801']) {
      seconds.value = invalid; confirm(); await click('Load model');
      assert.equal(calls.length, 2, 'invalid idle input cannot become a missing/default TTL');
    }
    seconds.value = '604800'; confirm(); await click('Load model');
    assert.equal(calls[2].ttl_seconds, 604800);
    assert.ok(calls.every(request => request.confirmed === true && request.config.contextLength === 4096));
    cards[1].checked=false;cards[1].listeners.get('change')();
    field('GPU offload').value='max';confirm();await click('Load model');
    assert.equal(calls.length,3,'cannot accidentally exclude every GPU in a GPU load');
    model.value='mlx-model';await model.listeners.get('change')();
    const captions=()=>all(root).filter(node=>node.className==='creator-field-label').map(node=>node.textContent).join('|');
    assert.doesNotMatch(captions(),/GPU offload|GPUs allowed for this load|Memory mapping|Engine configuration file contents/);
    const compression=field('MLX KV quantization');compression.value='custom';compression.listeners.get('change')();
    field('Cache precision (bits)').value='4';field('Quantization group size').value='64';field('Start compressing after (tokens)').value='256';
    confirm();await click('Load model');
    assert.deepEqual(calls[3].config.mlxKvCacheQuantization,{enabled:true,bits:4,groupSize:64,quantizedStart:256});
    assert.equal(calls[3].config.gpu,undefined,'hidden GGUF settings cannot leak into MLX requests');
    model.value='vllm-model';await model.listeners.get('change')();
    assert.match(captions(),/Engine configuration file contents/);assert.doesNotMatch(captions(),/GPU offload|MLX disk cache|Memory mapping/);
    model.value='future-model';await model.listeners.get('change')();
    assert.match(root.textContent,/has not identified a supported model format/);assert.match(root.textContent,/GPU offload|MLX disk cache/);
  } finally { mount.dispose(); }
});

test('owned instance actions re-enable after initialization without another Refresh',async()=>{
  const root=new Node('main'), calls=[];
  let finishUnload,finishStatus,statusReads=0;
  const owned={instance_id:'ar-owned',state:'ready',active_requests:0,request:{model_key:'Owned model',config:{contextLength:8192}},
    snapshot:{context_length:8192},inference_capacity:2};
  const options={available:true,config_schema:{properties:{contextLength:{type:'integer',minimum:512,maximum:32768}}},
    resource_budget:{total:{vram_bytes_by_device:{}}}};
  const client={invoke:async(path,{body})=>{
    calls.push(body?.action||path);
    if(path.startsWith('/resources'))return {gpu:{devices:[]}};
    if(body.action==='lmstudio.options')return options;
    if(body.action==='lmstudio.status')return ++statusReads===1?{instances:[owned]}:new Promise(resolve=>{finishStatus=resolve;});
    if(body.action==='lmstudio.unload')return new Promise(resolve=>{finishUnload=()=>{owned.state='released';resolve({instance:owned});};});
    assert.fail(body.action);
  }};
  const mount=createLMStudioRenderer({panel:()=>root,applicationClient:client,makeIdentity:()=> 'test',documentRef:{createElement:tag=>new Node(tag)}})();
  try{
    await settle();
    const unload=all(root).find(node=>node.tagName==='BUTTON'&&node.textContent==='Unload');
    assert.ok(unload);assert.equal(unload.disabled,false);
    assert.equal(calls.filter(action=>action==='lmstudio.status').length,1,'No extra status request should be needed');
    const pending=unload.listeners.get('click')();
    assert.equal(unload.disabled,true,'Management actions disable together during an effect');
    finishUnload();await pending;await settle();
    assert.equal(unload.disabled,true,'A completed action stays disabled until its status redraw, even on a slow status read');
    finishStatus({instances:[]});await settle();
    assert.equal(all(root).some(node=>node.tagName==='BUTTON'&&node.textContent==='Unload'),false);
  }finally{mount.dispose();}
});

test("the context default and maximum respect both schema and model bounds",async()=>{
  const root=new Node('main');
  const options={available:true,config_schema:{properties:{contextLength:{type:'integer',minimum:512,maximum:12000}}},
    unsupported_options:{},resource_budget:{total:{vram_bytes_by_device:{}}}};
  const downloaded=[{modelKey:'big',type:'llm',format:'gguf',maxContextLength:131072},
    {modelKey:'eight',type:'llm',format:'gguf',maxContextLength:8192},{modelKey:'zero',type:'llm',format:'gguf',maxContextLength:0}];
  const client={invoke:async(path,{body})=>{
    if(path.startsWith('/resources'))return {gpu:{devices:[]}};
    if(body.action==='lmstudio.options')return options;
    if(body.action==='lmstudio.status')return {instances:[]};
    if(body.action==='lmstudio.inventory')return {downloaded};
    assert.fail(body.action);
  }};
  const mount=createLMStudioRenderer({panel:()=>root,applicationClient:client,makeIdentity:()=> 'test',documentRef:{createElement:tag=>new Node(tag)}})();
  const field=title=>{
    const label=all(root).find(node=>['LABEL','DIV'].includes(node.tagName)&&node.children[0]?.textContent===title);
    assert.ok(label,title);return label.children.find(node=>['INPUT','SELECT','TEXTAREA'].includes(node.tagName));
  };
  try{
    await settle();
    assert.equal(field('Context length').value,'12000');
    assert.equal(field('Context length').max,'12000');
    const find=all(root).find(node=>node.tagName==='BUTTON'&&node.textContent==='Find models');
    await find.listeners.get('click')();await settle();
    const model=field('Downloaded model');
    for(const [key,expected] of [['big','12000'],['eight','8192'],['zero','12000']]){
      model.value=key;await model.listeners.get('change')();await settle();
      assert.equal(field('Context length').value,expected,key);
      assert.equal(field('Context length').max,expected,key);
    }
  }finally{mount.dispose();}
});
