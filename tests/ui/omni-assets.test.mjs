import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import {OmniClient} from "../../src/agent_rocko/ui/omni-client.js";
import {normalizeOmniWorkerLoadOptions} from "../../src/agent_rocko/ui/creative-workspaces.js";

test("custom model identity survives catalog validation and guided auxiliary load options",async()=>{
  const source=JSON.parse(fs.readFileSync(new URL('../../config/product/omni-engines.json',import.meta.url),'utf8'));
  const definition=structuredClone(source.engines.find(e=>e.engine_id==='ace_step'));
  definition.variants.push({variant_id:'custom:my-dit',display_name:'Custom DiT',estimated_vram_mb:8192,confidence:'qualified_with_limits',default:false});
  const client=new OmniClient({invoke:async()=>({schema_version:1,engines:[{definition,component_status:'installed',workers:[],runtime_ready:false,generic_worker_supervision_available:true,weighted_runtime_qualified:false}]})});
  assert.equal((await client.catalog()).engines[0].definition.variants.at(-1).variant_id,'custom:my-dit');
  const request=normalizeOmniWorkerLoadOptions('ace_step',{vaeVariant:'custom:my-vae',loadLm:true,lmVariant:'custom:my-lm',lmDevice:'cuda:0'});
  assert.equal(request.vae_variant,'custom:my-vae');assert.equal(request.lm_variant,'custom:my-lm');assert.equal(request.lm_device,'cuda:0');
  assert.throws(()=>normalizeOmniWorkerLoadOptions('ace_step',{vaeVariant:'custom:../../outside'}));
});

test("registration review and publication send exact typed selection and confirmation",async()=>{
  const calls=[];
  const client=new OmniClient({invoke:async(_path,{body})=>{
    calls.push(body);
    if(body.action==='asset_remove')return {identity:'custom:adapter',removed:true,downloaded_files_retained:true};
    return {asset:{engine_id:body.engine_id,kind:body.kind,name:body.name},status:body.dry_run?'planned':'registered'};
  }});
  const request={kind:'lora',name:'adapter',files:[{kind:'huggingface_file',repository_id:'Test/Adapter',revision:'a'.repeat(40),filename:'adapter_model.safetensors',sha256:'b'.repeat(64)}]};
  await client.registerAsset('ace_step',request);
  await client.registerAsset('ace_step',request,{dryRun:false});
  await client.removeAsset('ace_step','lora','adapter');
  assert.equal(calls[0].dry_run,true);assert.equal(calls[0].confirmation,undefined);
  assert.deepEqual(calls[1].files,request.files);assert.equal(calls[1].confirmation,'register-asset:ace_step:lora:adapter');
  assert.equal(calls[2].confirmation,'remove-asset:ace_step:lora:adapter');
});
