import assert from "node:assert/strict";
import test from "node:test";
import {ComfyClient, normalizeComfyLaunchConfiguration} from "../../src/agent_rocko/ui/comfy-client.js";
import {comfyLaunchConfigurationFromDraft} from "../../src/agent_rocko/ui/creative-workspaces.js";

test("guided startup options round-trip explicit zero/false and canonical review order",async()=>{
  const draft={instanceId:'options-test',port:18388,cpuMemoryMb:4096,vramMode:'cpu',precision:'fp16',previewMethod:'none',disablePinnedMemory:false,gpus:[],startupOptions:{reserve_vram:0,deterministic:false,unet_precision:'fp32'}};
  const configuration=comfyLaunchConfigurationFromDraft(draft);
  assert.deepEqual(configuration.startup_options,{reserve_vram:0,deterministic:false,unet_precision:'fp32'});
  const client=new ComfyClient({invoke:async(_path,{body})=>({status:'planned',configuration:{...body.configuration,startup_options:{unet_precision:'fp32',deterministic:false,reserve_vram:0}},loads_weights:false,starts_process:false,requires_h2:false})});
  const review=await client.planStart(configuration);
  assert.equal(review.status,'planned');
  assert.throws(()=>normalizeComfyLaunchConfiguration({...configuration,startup_options:[]}));
  assert.throws(()=>normalizeComfyLaunchConfiguration({...configuration,startup_options:{reserve_vram:NaN}}));
});
