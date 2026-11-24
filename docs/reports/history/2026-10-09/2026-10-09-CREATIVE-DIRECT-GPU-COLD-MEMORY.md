# Placement-aware standalone cold memory: C855

The C851 estimate booked a full converted CPU model even when the pinned built-in loader sends converted tensors directly to one CUDA device. The source now distinguishes that exact route from CPU/offload/manual/unknown loads. The exception is only for AnyGPT/Qwen7/Qwen3 with a validated single-device CUDA map, explicit allow_cpu=false, known built-in model_type, no quantization and no custom remote loader. Other cases retain the complete host-tensor estimate. Nemotron is excluded.

Every checkpoint byte, the explicit CPU allowance, 15% conversion workspace and 2GiB runtime allowance remain in cold headroom. The direct route omits only the second complete converted CPU model. Config dtype no longer earns a reduction: without actual tensor headers the estimate conservatively assumes at least one stored byte per element. This raises conservative fallbacks; it is not a claim that every CPU/offload variant fits. No estimate is capped to this machine, no configured reservation/floor is lowered, and exact fresh host/guest checks, cold-load fencing and uncertain-response retention are unchanged. The calculation remains an admission estimate, not a hard allocator cap or proven sufficient peak.

Installed Transformers modeling_utils.py matches the shadow's exact pinned5.15.1 source. Its core_model_loading.py places each materialized tensor directly using tensor.to(device=param_device,dtype=...), with at most four materialization threads. Those source identities are retained without importing the model. This supports the placement distinction; actual native peak/recovery qualification remains next. No mmap discount or assumed cold-start speed is claimed.

54 focused cases pass on final source, covering direct versus CPU/offload/auto, unknown/quantized/remote fallback, unchanged lease allowances, canonical inventory and existing worker lifecycle. A test executes the actual native _hf_load_kwargs to compare the selected route. Ruff and unchanged-line bytes pass. No model call or app package build occurred for this receipt.

The original AnyGPT UI install completed18:10:37UTC, was reconciled through its original operation ID, and the source/browser closed normally. A subsequent read-only observation found no sourcePID14, roughly51GiB available guest RAM and113732KiB file cache; Windows46.2GiB free. No global WSL shutdown. These demonstrate recovery at that observation, not a physical peak/freeze-cause finding. Whole creative operation remains OPEN; CL105 cancellation and native CL106 qualification remain.

Evidence: artifacts/maintenance/creative-standalone-load-planning-20261009/manifest.json.

