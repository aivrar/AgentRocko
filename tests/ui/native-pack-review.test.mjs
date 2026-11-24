import assert from 'node:assert/strict';
import test from 'node:test';
import {ComponentsClient,ComponentsClientError} from '../../src/agent_rocko/ui/components-client.js';

test('Magnitude review binds the publisher input and admits the pack install budget',async()=>{
  const component='inference.magnitude',checked='1792400000000000000',tag='@magnitudedev/cli@0.2.9';
  const preparation={schema_version:1,architecture:'x86_64',recipe:'magnitude-linux-asset',cuda:true,may_compile:false,
    working_runtime_unchanged_during_preparation:true,adapter_sha256:'a'.repeat(64),
    asset:{url:`https://github.com/magnitudedev/magnitude/releases/download/${encodeURIComponent(tag).replaceAll('%2F','/')}/magnitude-icn-base-linux-x64-gnu.tar.gz`,bytes:100,sha256:'b'.repeat(64),release_ref:tag,release_prerelease:false},
    download_bytes_upper_bound:100+256*1024,expanded_bytes_upper_bound:4*1024**3,
    release:{schema_version:1,component_id:component,channel:'stable',version:'0.2.9',revision:'c'.repeat(40),upstream_ref:tag,
      checked_at_ns:checked,source_url:'https://github.com/magnitudedev/magnitude/archive/'+'c'.repeat(40)+'.tar.gz',
      metadata_sha256:'d'.repeat(64),resolution_sha256:'e'.repeat(64)}};
  const review={schema_version:3,component_id:component,executes_commands:false,
    upstream_review:{schema_version:1,component_id:component,executes_commands:false,
      review_reference:'optional-release-review-'+'f'.repeat(64),resolved_version:'0.2.9',source_revision:'c'.repeat(40),
      source_channel:'stable',checked_at_ns:checked,selected_revision:0,notice:'Exact native runtime review',preparation}};
  const calls=[],job={job_id:'runtime-update-'+'a'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative(component,{releaseTarget:'latest',confirmExpensive:true}),review);
  await client.installNative(component,{review,confirmed:true,operationId:'magnitude-current',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.timeout_seconds,1800);
  preparation.asset.url='https://example.com/desktop-installer';
  await assert.rejects(()=>client.reviewNative(component),ComponentsClientError);
});

test('NInfer review retains its separate Linux release and exact CUDA runtime through installation',async()=>{
  const component='inference.ninfer-3090',checked='1792400000000000000',tag='v0.16.0-rtx3090',version='0.16.0-rtx3090';
  const preparation={schema_version:1,architecture:'x86_64',recipe:'ninfer-linux-asset',cuda:true,may_compile:false,
    working_runtime_unchanged_during_preparation:true,runtime_support_sha256:'a'.repeat(64),
    asset:{url:`https://github.com/ashalliants/ninfer-3090/releases/download/${tag}/ninfer-rtx3090-linux-x64-${version}.tar.gz`,bytes:100,sha256:'b'.repeat(64),release_ref:tag,release_prerelease:false},
    runtime_asset:{url:'https://files.pythonhosted.org/packages/bc/46/a92db19b8309581092a3add7e6fceb4c301a3fd233969856a8cbf042cd3c/nvidia_cuda_runtime_cu12-12.9.79-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
      bytes:3493179,sha256:'c'.repeat(64),release_ref:'12.9.79',release_prerelease:false},
    download_bytes_upper_bound:3493279,expanded_bytes_upper_bound:4*1024**3,
    release:{schema_version:1,component_id:component,channel:'stable',version,revision:'d'.repeat(40),upstream_ref:tag,
      checked_at_ns:checked,source_url:'https://github.com/ashalliants/ninfer-3090/archive/'+'d'.repeat(40)+'.tar.gz',
      metadata_sha256:'e'.repeat(64),resolution_sha256:'f'.repeat(64)}};
  const review={schema_version:3,component_id:component,executes_commands:false,upstream_review:{schema_version:1,
    component_id:component,executes_commands:false,review_reference:'optional-release-review-'+'a'.repeat(64),
    resolved_version:version,source_revision:'d'.repeat(40),source_channel:'stable',checked_at_ns:checked,
    selected_revision:0,notice:'Current Linux NInfer',preparation}};
  const calls=[],job={job_id:'runtime-update-'+'a'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative(component,{releaseTarget:'latest',confirmExpensive:true}),review);
  await client.installNative(component,{review,confirmed:true,operationId:'ninfer-current',timeoutSeconds:895});
  assert.deepEqual(calls.at(-1).body.reviewed_bundle,review);
  preparation.runtime_asset.url=preparation.runtime_asset.url.replace('files.pythonhosted.org','unrelated.example');
  await assert.rejects(()=>client.reviewNative(component),ComponentsClientError);
});

test('current tqLLM binds the tool-ID compatibility patch through review and background admission',async()=>{
  const component='inference.tqllm',revision='c'.repeat(40),checked='1792400000000000000';
  const preparation={schema_version:1,architecture:'x86_64',recipe:'tqllm-cmake',cuda:true,may_compile:true,asset:null,
    working_runtime_unchanged_during_preparation:true,adapter_sha256:'a'.repeat(64),runtime_support_sha256:'b'.repeat(64),
    tool_id_patch_sha256:'f'.repeat(64),download_bytes_upper_bound:512*1024**2,expanded_bytes_upper_bound:8*1024**3,
    release:{schema_version:1,component_id:component,channel:'default_branch',version:revision,revision,upstream_ref:revision,
      checked_at_ns:checked,source_url:`https://github.com/turbo-tan/tqllm/archive/${revision}.tar.gz`,
      metadata_sha256:'d'.repeat(64),resolution_sha256:'e'.repeat(64)}};
  const review={schema_version:3,component_id:component,executes_commands:false,upstream_review:{schema_version:1,
    component_id:component,executes_commands:false,review_reference:'optional-release-review-'+'a'.repeat(64),
    resolved_version:revision,source_revision:revision,source_channel:'default_branch',checked_at_ns:checked,
    selected_revision:0,notice:'Distinct tool-call IDs are preserved.',preparation}};
  const calls=[],job={job_id:'runtime-update-'+'a'.repeat(40),state:'queued',active:true,revision:1,message:'Queued',created_at_ns:Date.now()*1e6};
  const client=new ComponentsClient({async invoke(path,options){calls.push(options);return options.body.action==='native_review'?structuredClone(review):job;}});
  assert.deepEqual(await client.reviewNative(component,{releaseTarget:'latest',confirmExpensive:true}),review);
  await client.installNative(component,{review,confirmed:true,operationId:'tqllm-current',timeoutSeconds:1800});
  assert.equal(calls.at(-1).body.reviewed_bundle.upstream_review.preparation.tool_id_patch_sha256,'f'.repeat(64));
  delete preparation.tool_id_patch_sha256;
  await assert.rejects(()=>client.reviewNative(component),ComponentsClientError);
});
