# Complete MiniMax inventory and Qwen text generation: C850

Read and exact-byte archived shadow reply171453 and its full linked C844-C848 report. Three source findings are corrected together before the next heavy worker test.

MiniMax now verifies the complete two indexed component shard sets plus both unsharded components before summing headers. Missing/unexpected weights, malformed or escaping shard references, and failed subtree traversal refuse. The check still reads bounded metadata, not tensor payloads. Its dedicated load also requires the computed offload-adjusted GPU amount from GPU capacity alone; ample CPU RAM cannot satisfy missing VRAM. The existing broker remains a separate backstop.

Qwen2.5 plain and streaming inference now call its multimodal Thinker directly. Installed Transformers5.15.1 source confirms the outer wrapper unconditionally touches the absent talker before its text-only return. Constructor suppression fromC848 remains; inputs are placed on the Thinker's actual device, generation limits and image inputs are preserved, and the shared joined streamer/abort path is unchanged. Qwen3 and other wrappers retain their prior selection. This fixes a C848 source regression before new weighted qualification; prior successful old-worker Qwen results are not reclassified.

65 focused cases pass on final bytes, including12 actual adapter text/image/plain/stream cases, four partial inventory/admission failures and insufficient-GPU/ample-RAM refusal. Complete fake indexes replace the old placeholder fixtures. Ruff is clean; unchanged line endings are exact. No additional model run or memory-savings claim.

Evidence correction carried forward: C846's Windows sample series reached0.90185GiB available about49.95seconds before the audio artifact. The real minimum and subsequent recovery were unobserved. Its explicit30720MiB reservation was already close to C845's30508 estimate, so the default correction cannot be credited as preventing that observed shortfall. Worker VmHWM is peak resident memory, not anonymous memory. Page-cache/compression causation remains unproven. Generic Omni cold-load reservation and bounded cleanup remain next before loading AnyGPT.

AnyGPT retry756 is running through visible UI with the verified1795-second field. Source parentC849 was launched before this batch; child code is read on next launch. No build/activation, paid call or GPU LLM. Full R01-R26 operation remains OPEN.

Evidence:artifacts/maintenance/creative-minimax-inventory-and-qwen-text-20261009/manifest.json.

