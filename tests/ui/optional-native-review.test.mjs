import assert from "node:assert/strict";
import test from "node:test";
import {ComponentsClient, ComponentsClientError} from "../../src/agent_rocko/ui/components-client.js";
import {nativeInstallTimeoutLimit} from "../../src/agent_rocko/ui/native-install-limits.js";

function bundle() {
  const component = "inference.llama-cpp.stock";
  const checked = "1792412345678901234";
  return {schema_version: 3, component_id: component, executes_commands: false,
    upstream_review: {schema_version: 1, review_reference: "optional-release-review-" + "a".repeat(64),
      component_id: component, resolved_version: "0.7.0", source_revision: "b".repeat(40), source_channel: "stable",
      checked_at_ns: checked, selected_revision: 0, executes_commands: false, notice: "Exact reviewed installation",
      preparation: {schema_version: 1, architecture: "x86_64", recipe: "llama-cmake", cuda: false,
        asset: null, download_bytes_upper_bound: 512 * 1024**2, expanded_bytes_upper_bound: 4 * 1024**3,
        may_compile: true, working_runtime_unchanged_during_preparation: true,
        release: {schema_version: 1, component_id: component, channel: "stable", version: "0.7.0",
          revision: "b".repeat(40), upstream_ref: "v0.7.0", source_url: "https://github.com/ggml-org/llama.cpp/archive/" + "b".repeat(40) + ".tar.gz",
          checked_at_ns: checked, metadata_sha256: "c".repeat(64), resolution_sha256: "d".repeat(64)}}}};
}

test("captured Strata server review survives the typed client and permits its bounded native build", async()=>{
  const {readFileSync}=await import('node:fs');
  const review=JSON.parse(readFileSync(new URL('../fixtures/strata-native-review.json',import.meta.url),'utf8'));
  const job={job_id:'runtime-update-'+'f'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const calls=[];
  const client=new ComponentsClient({async invoke(_path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative('inference.strata'),review);
  await client.installNative('inference.strata',{review,confirmed:true,operationId:'strata-native-build',timeoutSeconds:7200});
  assert.equal(calls.at(-1).body.timeout_seconds,7200);
  assert.deepEqual(calls.at(-1).body.reviewed_bundle,review);
  const nested=structuredClone(review);
  nested.upstream_review.preparation.native_build.patch_sha256="c02c0a92b4e6e37fc7e15c70b2888884800909fc4f140d384856c00b6672d70d";
  const nestedClient=new ComponentsClient({async invoke(){return nested;}});
  assert.deepEqual(await nestedClient.reviewNative('inference.strata'),nested);
  for(const mutate of [
    r=>{r.upstream_review.preparation.native_build.revision='b'.repeat(40);},
    r=>{r.upstream_review.preparation.native_build.source_url='https://example.org/source.tar.gz';},
    r=>{r.upstream_review.preparation.native_build.patch_sha256='b'.repeat(64);},
    r=>{r.upstream_review.preparation.native_build.cuda_architectures='86;86';},
    r=>{r.upstream_review.preparation.native_build.cuda_architectures='native';},
    r=>{r.upstream_review.preparation.native_build.toolchain_sha256='bad';},
    r=>{r.upstream_review.preparation.native_build=null;},
    r=>{r.upstream_review.preparation.may_compile=false;},
    r=>{r.upstream_review.preparation.asset.sha256='b'.repeat(64);},
    r=>{r.upstream_review.preparation.download_bytes_upper_bound++;},
  ]) {
    const changed=structuredClone(review);mutate(changed);
    const invalidClient=new ComponentsClient({async invoke(){return changed;}});
    await assert.rejects(()=>invalidClient.reviewNative('inference.strata'),ComponentsClientError);
  }
});

test("BeeLlama official CUDA 12.4 binary preserves exact metadata and gets a download budget", async()=>{
  const review=bundle(), prep=review.upstream_review.preparation, source=prep.release;
  review.component_id=review.upstream_review.component_id=source.component_id='inference.beellama';
  source.version=review.upstream_review.resolved_version='0.4.8';source.upstream_ref='v0.4.8';
  source.source_url='https://github.com/Anbeeld/beellama.cpp/archive/'+'b'.repeat(40)+'.tar.gz';
  Object.assign(prep,{recipe:'beellama-linux-cuda-asset',cuda:true,may_compile:false,download_bytes_upper_bound:1536*1024**2,
    asset:{url:'https://github.com/Anbeeld/beellama.cpp/releases/download/v0.4.8/beellama-v0.4.8-bin-ubuntu-cuda-12.4-x64.tar.gz',
      bytes:1292756313,sha256:'e'.repeat(64),release_ref:'v0.4.8',release_prerelease:false}});
  const calls=[],job={job_id:'runtime-update-'+'f'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative(review.component_id),review);
  await client.installNative(review.component_id,{review,confirmed:true,operationId:'bee-official',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.timeout_seconds,1800);
  await assert.rejects(()=>client.installNative(review.component_id,{review,confirmed:true,operationId:'bee-too-long',timeoutSeconds:1801}),RangeError);
  prep.asset.url=prep.asset.url.replace('12.4','13.3');
  await assert.rejects(()=>client.reviewNative(review.component_id),ComponentsClientError);
});

test("current native review survives the browser round trip and installs as a background job", async () => {
  const review = bundle(), calls = [];
  const job = {job_id: "runtime-update-" + "e".repeat(40), state: "queued", active: true,
    revision: 1, message: "Queued", created_at_ns: 1792412345678900000};
  const client = new ComponentsClient({async invoke(path, options) {
    calls.push([path, options]);
    return options.body.action === "native_review" ? JSON.parse(JSON.stringify(review)) : job;
  }});
  const actual = await client.reviewNative(review.component_id, {releaseTarget: "latest", confirmExpensive: true});
  assert.deepEqual(actual, review);
  assert.equal(calls[0][1].body.release_target, "latest");
  assert.equal(await client.installNative(review.component_id, {review: actual, confirmed: true, operationId: "current-install"}), job);
  assert.equal(calls[1][1].body.action, "runtime_native_install");
  assert.equal(calls[1][1].body.reviewed_bundle.upstream_review.checked_at_ns, "1792412345678901234");
  assert.ok(calls[1][1].timeoutMs <= 15000);
});

test("current review refuses rounded timestamps and source mismatches before installation", async () => {
  for (const mutate of [r => {r.upstream_review.checked_at_ns = 1792412345678901234;},
    r => {r.upstream_review.preparation.release.revision = "f".repeat(40);}]) {
    const review = bundle(); mutate(review);
    const client = new ComponentsClient({async invoke() {return review;}});
    await assert.rejects(() => client.reviewNative(review.component_id), ComponentsClientError);
  }
});

test("SDK defaults follow the review budget and explicit shorter timeouts stay explicit", async () => {
  for (const bee of [false, true]) {
    const review = bundle(), prep = review.upstream_review.preparation, source = prep.release;
    if (bee) {
      review.component_id = review.upstream_review.component_id = source.component_id = "inference.beellama";
      source.version = review.upstream_review.resolved_version = "0.4.8";
      source.upstream_ref = "v0.4.8";
      source.source_url = "https://github.com/Anbeeld/beellama.cpp/archive/" + "b".repeat(40) + ".tar.gz";
      prep.cuda = true;
      prep.runtime_support_sha256 = "e".repeat(64);
    }
    const calls = [];
    const client = new ComponentsClient({async invoke(_path, options) {
      calls.push(options);
      return {job_id: "runtime-update-" + "f".repeat(40), state: "queued", active: true,
        revision: 1, message: "Queued", created_at_ns: Date.now() * 1e6};
    }});
    const options = {review, confirmed: true, operationId: "sdk-default-build"};
    await client.installNative(review.component_id, options);
    assert.equal(calls[0].body.timeout_seconds, bee ? 10800 : 7200);
    await client.installNative(review.component_id, {...options, timeoutSeconds: 300});
    assert.equal(calls[1].body.timeout_seconds, 300);
    await assert.rejects(() => client.installNative(review.component_id,
      {...options, timeoutSeconds: null}), RangeError);
    assert.equal(calls.length, 2);
  }
});

test("Bee source accepts its bounded three-hour budget through the typed client", async () => {
  const review = bundle(), prep = review.upstream_review.preparation, source = prep.release;
  review.component_id = review.upstream_review.component_id = source.component_id = "inference.beellama";
  source.version = review.upstream_review.resolved_version = "0.4.8";
  source.upstream_ref = "v0.4.8";
  source.source_url = "https://github.com/Anbeeld/beellama.cpp/archive/" + "b".repeat(40) + ".tar.gz";
  prep.cuda = true;
  prep.runtime_support_sha256 = "e".repeat(64);
  const calls = [];
  const client = new ComponentsClient({async invoke(_path, options) {
    calls.push(options);
    return {job_id: "runtime-update-" + "f".repeat(40), state: "queued", active: true,
      revision: 1, message: "Queued", created_at_ns: Date.now() * 1e6};
  }});
  await client.installNative(review.component_id, {review, confirmed: true,
    operationId: "bee-source-budget", timeoutSeconds: 10800});
  assert.equal(calls[0].body.timeout_seconds, 10800);
  await assert.rejects(() => client.installNative(review.component_id, {review, confirmed: true,
    operationId: "bee-over-budget", timeoutSeconds: 10801}), RangeError);
  assert.equal(calls.length, 1);
});

test("source builds accept 7200 seconds through the typed background client and rendered limit", async () => {
  const review = bundle(), calls = [];
  const job = {job_id: "runtime-update-" + "e".repeat(40), state: "queued", active: true,
    revision: 1, message: "Queued", created_at_ns: 1792412345678900000};
  const client = new ComponentsClient({async invoke(path, options) {calls.push(options);return job;}});
  await client.installNative(review.component_id, {review, confirmed: true, operationId: "long-build", timeoutSeconds: 7200});
  assert.equal(calls[0].body.timeout_seconds, 7200);
  await assert.rejects(() => client.installNative(review.component_id, {review, confirmed: true, operationId: "too-long", timeoutSeconds: 7201}), RangeError);
  assert.equal(calls.length, 1);
  assert.equal(nativeInstallTimeoutLimit(review), 7200);
  const {readFileSync} = await import("node:fs");
  const app = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  assert.match(app, /timeout\.max = String\(nativeInstallTimeoutLimit\(review\)\)/);
  assert.match(app, /modelsState\.management\.timeoutSeconds = nativeInstallDefaultTimeout\(review\)/);
  const prep=review.upstream_review.preparation;
  Object.assign(prep,{recipe:'llama-linux-cpu-asset',may_compile:false,
    asset:{url:'https://github.com/ggml-org/llama.cpp/releases/download/v0.7.0/llama-v0.7.0-bin-ubuntu-x64.tar.gz',bytes:100,sha256:'d'.repeat(64),release_ref:'v0.7.0',release_prerelease:false}});
  await assert.rejects(() => client.installNative(review.component_id, {review, confirmed: true, operationId: "asset-too-long", timeoutSeconds: 7200}), RangeError);
  assert.equal(calls.length, 1);
});

test("current Python preparation preserves its ABI and accepts a bounded background budget", async()=>{
  const review=bundle(),component='omni.comfyui';
  review.component_id=review.upstream_review.component_id=review.upstream_review.preparation.release.component_id=component;
  const prep=review.upstream_review.preparation;
  Object.assign(prep,{recipe:'isolated-python-wheels',python_version:'3.12.14',may_compile:false,cuda:false});
  prep.release.source_url='https://github.com/Comfy-Org/ComfyUI/archive/'+'b'.repeat(40)+'.tar.gz';
  const calls=[],job={job_id:'runtime-update-'+'f'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?JSON.parse(JSON.stringify(review)):job;}});
  const saved=await client.reviewNative(component,{releaseTarget:'latest',confirmExpensive:true});
  assert.deepEqual(saved,review);
  await client.installNative(component,{review:saved,confirmed:true,operationId:'python-install',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.timeout_seconds,1800);
  await assert.rejects(()=>client.installNative(component,{review:saved,confirmed:true,operationId:'too-long',timeoutSeconds:1801}),RangeError);
  prep.python_version='3.14.7';
  await assert.rejects(()=>client.reviewNative(component),ComponentsClientError);
});

test("official CUDA review keeps its exact matching runtime through the browser", async()=>{
  const review=bundle(), prep=review.upstream_review.preparation;
  prep.recipe="llama-linux-cuda-asset";prep.cuda=true;prep.may_compile=false;
  prep.asset={url:"https://github.com/ggml-org/llama.cpp/releases/download/b11669/llama-b11669-bin-ubuntu-cuda-12.8-x64.tar.gz",
    bytes:100,sha256:"d".repeat(64),release_ref:"b11669",release_prerelease:true};
  prep.runtime_asset={...prep.asset,url:prep.asset.url.replace(/[^/]+$/,name=>`cudart-${name}`),bytes:200,sha256:"e".repeat(64)};
  const client=new ComponentsClient({async invoke(){return JSON.parse(JSON.stringify(review));}});
  assert.deepEqual(await client.reviewNative(review.component_id),review);
  prep.runtime_asset.release_ref="b99999";
  await assert.rejects(()=>client.reviewNative(review.component_id),ComponentsClientError);
});

test("Strata review preserves its paired engine/control inputs and Python install budget",async()=>{
  const review=bundle(),source=review.upstream_review.preparation.release,prep=review.upstream_review.preparation;
  review.component_id=review.upstream_review.component_id=source.component_id='inference.strata';
  source.upstream_ref='v0.2.0-beta';source.version=review.upstream_review.resolved_version='0.2.0-beta';
  source.source_url='https://github.com/Niko1221/Strata/archive/'+'b'.repeat(40)+'.tar.gz';
  const prefix='https://github.com/Niko1221/Strata/releases/download/v0.2.0-beta/';
  Object.assign(prep,{recipe:'strata-release-components',cuda:true,may_compile:false,component_version:'0.1.45.3',
    python_family:'3.12',adapter_sha256:'a'.repeat(64),
    download_bytes_upper_bound:300 + 128 * 1024 ** 2,expanded_bytes_upper_bound:8 * 1024 ** 3,
    asset:{url:prefix+'strata-engine-0.1.45.3-linux-x86_64-cuda-cuda13.tar.gz',bytes:100,sha256:'c'.repeat(64),release_ref:source.upstream_ref,release_prerelease:false},
    control_asset:{url:prefix+'strata-control-0.1.45.3-linux-x86_64.tar.gz',bytes:200,sha256:'d'.repeat(64),release_ref:source.upstream_ref,release_prerelease:false}});
  const calls=[],job={job_id:'runtime-update-'+'f'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative(review.component_id),review);
  await client.installNative(review.component_id,{review,confirmed:true,operationId:'strata-install',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.timeout_seconds,1800);
  prep.control_version='0.1.49.1';
  prep.control_asset.url=prep.control_asset.url.replace('0.1.45.3','0.1.49.1');
  assert.deepEqual(await client.reviewNative(review.component_id),review);
  await client.installNative(review.component_id,{review,confirmed:true,operationId:'strata-split-install',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.reviewed_bundle.upstream_review.preparation.control_version,'0.1.49.1');
  for(const invalidVersion of [null,'bad','0.1.49.2']) {
    prep.control_version=invalidVersion;
    await assert.rejects(()=>client.reviewNative(review.component_id),ComponentsClientError);
  }
  delete prep.control_version;
  await assert.rejects(()=>client.reviewNative(review.component_id),ComponentsClientError);
  prep.control_asset.url=prep.control_asset.url.replace('0.1.49.1','0.1.45.3');
  prep.control_asset.url=prep.control_asset.url.replace('0.1.45.3','0.1.45.2');
  await assert.rejects(()=>client.reviewNative(review.component_id),ComponentsClientError);
});

test("an installed current engine exposes preparation consent; unsupported recipes keep bundled controls",async()=>{
  const {readFileSync}=await import('node:fs');const vm=await import('node:vm');
  const source=readFileSync(new URL('../../src/agent_rocko/ui/app.js',import.meta.url),'utf8');
  function declaration(name){const start=source.indexOf(`function ${name}(`);assert.ok(start>=0);return source.slice(start,source.indexOf('\n}',start)+2);}
  class Node{
    constructor(tag,text=''){this.tag=tag;this.children=[];this.text=text;this.listeners={};}
    append(...children){this.children.push(...children);}
    get childElementCount(){return this.children.length;}
    addEventListener(name,handler){this.listeners[name]=handler;}
    setAttribute(){}
  }
  let confirmed=false;
  const element=(tag,_class,text)=>new Node(tag,text);
  const render=vm.runInNewContext(['componentManagementButton','componentConfirmationControl','renderComponentManagement'].map(declaration).join('\n')+'\nrenderComponentManagement',{element});
  const offer={id:'inference.llama-cpp.stock',installed_status:'installed',expensive:true,installability:{lifecycle:'native_archive',status:'ready'}};
  const state={status:'idle',confirmExpensive:false,review:null,releasePlan:null,error:null};
  const caps={native_execution_available:true,manage_actions:['native_review','native_release_plan'],current_native_component_ids:[offer.id]};
  const actions={setConfirmExpensive:value=>{confirmed=value;},reviewInstall(){},reviewRelease(){},setReleaseTarget(){}};
  const all=node=>[node,...node.children.flatMap(all)];
  const nodes=all(render(offer,state,caps,actions));
  const consent=nodes.find(node=>node.tag==='input'&&node.type==='checkbox');assert.ok(consent);
  consent.checked=true;consent.listeners.change();assert.equal(confirmed,true);
  assert.ok(nodes.some(node=>node.tag==='select'));
  const unsupported=all(render({...offer,id:'inference.ninfer-3090'},state,caps,actions));
  assert.equal(unsupported.some(node=>node.tag==='select'||node.text==='Review update'),false);
  const freshComfy={...offer,id:'omni.comfyui',installed_status:'absent',installability:{lifecycle:'component_pack',status:'blocked'}};
  const pythonCaps={...caps,general_pack_lifecycle_available:true,current_python_component_ids:['omni.comfyui'],
    manage_actions:['native_review','pack_review','pack_recover']};
  const pythonNodes=all(render(freshComfy,state,pythonCaps,actions));
  assert.ok(pythonNodes.some(node=>node.tag==='select'&&node.value==='latest'));
  assert.equal(pythonNodes.find(node=>node.text==='Review installation').disabled,false);
  // The shipped Comfy base is a Python bundle, rather than an optional pack.
  const bundledComfy={...freshComfy,installed_status:'installed',installability:{lifecycle:'python_bundle',status:'ready'}};
  const bundledNodes=all(render(bundledComfy,state,pythonCaps,actions));
  assert.equal(bundledNodes.find(node=>node.text==='Review update').disabled,false);
  assert.ok(bundledNodes.some(node=>node.tag==='input'&&node.type==='checkbox'));
});
