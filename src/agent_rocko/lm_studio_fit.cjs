"use strict";
// Public SDK estimates only: no load, unload, file write or private RPC.
function identity(value) { return String(value).toLowerCase().replace(/^gpu-/, "").replaceAll("-", ""); }
function placement(config, resources, survey) {
  const gpu = {...config.gpu};
  const reserved = Object.keys(resources.vram_bytes_by_device);
  if (gpu.ratio === "off") {
    if (reserved.length) throw Error("CPU fitting needs no GPU reservation. Clear GPU budgets or enable GPU offload.");
    return {...config, gpu, offloadKVCacheToGpu:false};
  }
  if (reserved.length !== 1) throw Error("Automatic context fitting needs one GPU budget. Multiple-GPU loads remain available with manual context.");
  if (survey.state !== "available" || survey.engines.length !== 1) throw Error("A single verified LM Studio GPU map is required for fitting.");
  const engine=survey.engines[0];
  if (engine.changes_device_order) throw Error("Reordered GPU selectors cannot be fitted automatically.");
  const matches=engine.devices.filter(device=>Object.values(device.identity).some(value=>identity(value)===identity(reserved[0])));
  if (matches.length!==1) throw Error("The reserved GPU could not be matched by stable identity. No GPU index was guessed.");
  const selected=matches[0], id=selected.sdk_device_id;
  if (!Number.isSafeInteger(id) || id<0 || id>255 || (engine.visible_device_ids && !engine.visible_device_ids.includes(id))
      || selected.dedicated_memory_bytes !== selected.total_memory_bytes) throw Error("Fitting needs a visible GPU with dedicated memory.");
  if (gpu.mainGpu!==undefined && gpu.mainGpu!==id || gpu.disabledGpus?.includes(id)) throw Error("GPU placement conflicts with the reserved card.");
  return {...config, gpu:{...gpu, mainGpu:id, disabledGpus:engine.devices.map(d=>d.sdk_device_id).filter(other=>other!==id)}};
}

async function fitContext({model, config, resources, survey, estimate}) {
  if (model?.format!=="gguf" || !Number.isSafeInteger(model.maxContextLength) || model.maxContextLength<512)
    throw Error("This model has no supported GGUF context estimate. Use manual load settings.");
  const chosen={keepModelInMemory:false,tryMmap:true,...placement(config,resources,survey)};
  const upper=Math.min(config.contextLength,model.maxContextLength);
  const memoryBudget=resources.ram_bytes, vramBudget=Object.values(resources.vram_bytes_by_device).reduce((a,b)=>a+b,0);
  let calls=0;
  async function check(tokens) {
    if (++calls>16) throw Error("Context fitting exceeded its estimate bound.");
    const value=await estimate({...chosen,contextLength:tokens});
    const memory=value?.memory;
    if (!memory || !["high","low"].includes(memory.confidence) ||
        ![memory.totalBytes,memory.totalVramBytes,memory.modelBytes].every(v=>typeof v==="number"&&Number.isFinite(v)&&v>=0)
        || memory.totalBytes<=0 || memory.modelBytes<=0 || memory.totalVramBytes>memory.totalBytes || typeof value.passesGuardrails!=="boolean")
      throw Error("LM Studio returned an unavailable memory estimate. Use manual settings; nothing was loaded.");
    if(chosen.gpu.ratio==="off" && memory.totalVramBytes>0)
      throw Error("LM Studio reports GPU memory for this CPU-only setup; use manual settings. Nothing was loaded.");
    const margin=memory.confidence==="low"?1.25:1.10;
    // Overall bytes include VRAM. Count host residency once, plus helper/cache
    // overhead. Explicit RAM retention needs the full host copy reservation.
    const hostBytes=chosen.gpu.ratio==="off"||chosen.keepModelInMemory===true||chosen.tryMmap===false?memory.totalBytes:memory.totalBytes-memory.totalVramBytes;
    const overhead=chosen.gpu.ratio==="off"?0:(256+32*(chosen.maxParallelPredictions||1))*1024**2;
    const mib=1024**2, rounded=bytes=>Math.ceil(bytes/mib)*mib;
    const ram=rounded(hostBytes*margin+overhead), vram=rounded(memory.totalVramBytes*margin);
    const fits=value.passesGuardrails && ram<=memoryBudget && vram<=vramBudget;
    return {fits, estimate:value, margin, resources:{...resources,ram_bytes:ram,
      vram_bytes_by_device:Object.fromEntries(Object.keys(resources.vram_bytes_by_device).map(id=>[id,vram]))}};
  }
  let selected=await check(512), tokens=512;
  if (!selected.fits) throw Error("Even 512 tokens do not fit the available memory budgets and LM Studio guardrails. Reduce other loads or review reservations.");
  let low=0, high=Math.floor((upper-512)/256);
  while (low<high) {
    const middle=Math.ceil((low+high)/2), candidate=512+middle*256, outcome=await check(candidate);
    if (outcome.fits) { low=middle;tokens=candidate;selected=outcome; } else high=middle-1;
  }
  if (tokens<upper && upper-tokens<256) {
    const outcome=await check(upper);
    if(outcome.fits){tokens=upper;selected=outcome;}
  }
  return {config:{...chosen,contextLength:tokens}, resources:selected.resources, estimate:selected.estimate, safety_margin:selected.margin,
    estimates:calls, context_step:256, upper_context:upper,
    note:"Largest tested context in 256-token steps within your ceiling; memory estimates are not guarantees. Load still requires resource admission."};
}
module.exports={fitContext};
