# Local inference: methods to test alongside Strata

**Execution scope update:** the expanded finite candidate wave is closed. See the [measured comparison](2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md) and [final handoff](2026-10-11-LOCAL-INFERENCE-FINITE-WAVE-HANDOFF.md). Each shortlisted candidate has an actual result or explicit limitation; several remain unqualified. The original research and three-lane prioritization below are historical, and private tests are not installed delivery.

Research date: 2026-10-11. **Research and proposed trials only. No runtime installation, model download, build, model call or new AR qualification in this document.**

## Decision

Strata remains worth a bounded trial. The strongest additional leads are NInfer-3090 for dense Qwen, HyperQwen for vLLM throughput, BeeLlama/llamAmpere for compressed context, and FreeToken for adaptive MoE offloading. These solve different bottlenecks; none is a universal replacement for AR's existing engines.

Keep the first execution batch to three lanes: **Strata, NInfer-3090, and one compatible compressed-cache challenger**. Choose that challenger after a short binary/model compatibility check, preferring reuse of existing weights. HyperQwen and FreeToken are prioritized follow-ups for a demonstrated concurrency or offload gap, not extra dependencies to install immediately. A failed resource preflight is a valid disposition, not a reason to freeze the desktop or expand the machine's limits.

This supplements, rather than replaces:

- [Source options and live follow-up status](2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md).
- [Original adaptive local inference plan](2026-10-10-LOCAL-INFERENCE-RESOURCE-ADAPTIVE-WORK-PLAN.md).
- [Research source index with exact commits and document hashes](artifacts/maintenance/local-inference-methods-research-20261011/upstream-index.json).
- [Supporting source snapshots](artifacts/maintenance/local-inference-methods-research-20261011/supporting-sources.json).

## What the search established

Searches included Qwen/3090/Strata/DFlash discussions on X, indexed public posts, developer repositories and benchmark reports. Direct X retrieval was limited: the located JakeKAllDay post could not be opened. Indexed social discussions were useful leads, but their reposted numbers are not qualification evidence. Technical recommendations below use the projects' own documentation/code. This is a practical shortlist, not a claim to have surveyed every X post.

GitHub branch documentation changed during research. The saved snapshots therefore use commit URLs, not an assumption that all forks or releases have the same features. They record what was reviewed, not approved build identities. Recheck the selected release and its dependencies before execution.

## Ranked candidates and distinct value

| Candidate | Why it is relevant | First decision / material limitation |
| --- | --- | --- |
| **Strata** | Large Qwen MoE expert placement/caching across GPU and host memory; a possible larger-model role | First-wave conditional trial. Host/pinned-memory peak must fit the actual WSL and Windows headroom. Start one slot, then test the 3090/3060 split if admitted. More slots can displace expert cache. [Source](https://github.com/Niko1221/Strata), [batching](https://github.com/Niko1221/Strata/blob/main/docs/BATCHING.md). |
| **NInfer-3090, ashalliants fork** | Specialized dense Qwen 27B serving on SM86, with speculative decoding, state reuse and bounded parallel requests | First-wave candidate. Requires its own versioned `.ninfer` weights, not the existing GGUF. Upstream distinguishes a shared context pool from per-request limits; C8 is not eight occupied huge windows. Physical multi-GPU execution is not qualified in the inspected current engine. [Source](https://github.com/ashalliants/ninfer-3090), [serving details](https://github.com/ashalliants/ninfer-3090/blob/master/docs/serving.md). |
| **BeeLlama** | KVarN compressed KV plus an exact recent-token tail; can trade cache density against preservation of recent working context | First-wave cache candidate, subject to exact Qwen architecture and backend support. Start a moderate cache format, not its smallest setting. Upstream recommends testing K/V 5/4 with a 1,024-token tail; statistical quality measurements do not prove editing/tool quality. [Features](https://github.com/Anbeeld/beellama.cpp/blob/main/docs/beellama-features.md). |
| **llamAmpere** | Ampere-focused kernels, MTP and SJ-KVaRN; an alternative cache challenger to BeeLlama | Check alongside BeeLlama, initially execute only one. Its showcased Swift checkpoints differ from the existing Qwen baseline, and some measurements use a 3090 Ti. Separate engine improvements from changed weights. RAM/disk prompt caching must obey AR's budgets. [Source](https://github.com/JakeATX/llamAmpere). |
| **HyperQwen** | A pinned vLLM patch/model-preparation stack for dense Qwen, with separate latency and batching profiles | High-priority second wave if worker-pool throughput remains limiting. Its 64-request headline uses 128 input/512 output tokens, not 64 deep-context agents. Use a separate owned environment; never patch AR's qualified vLLM or creative Python environment in place. [Source](https://github.com/syv-ai/HyperQwen). |
| **FreeToken** | Bandwidth-adaptive CPU/GPU MoE execution, hot-expert caching and memory reallocation between experts and context | High-priority offload comparison if Strata exposes a gap. Inspect a smaller MoE first. Current docs require Linux/CUDA 13 and describe paired prebuilt runtime/kernel wheels; generic installation may still compile kernels. Its Qwen Flash-Next path alone pins a 47.7 GiB host table, making that profile unsuitable as the first trial under AR's current 52 GiB WSL limit. [Source](https://github.com/FlashML-org/FreeToken), [installation](https://github.com/FlashML-org/FreeToken/blob/main/docs/install.md), [models](https://github.com/FlashML-org/FreeToken/blob/main/docs/models.md). |

NInfer fork selection matters. Don-Chad's inspected branch explicitly disables RotorQuant rk8v4 and has different delivery/qualification from ashalliants. Do not combine one fork's speed, another's supported cache formats and a third one's release archive. [Don-Chad source](https://github.com/Don-Chad/ninfer-3090).

HyperQwen's unusually fast prompt-copying result is a distinct workload, not its ordinary reasoning speed. Its documentation also finds speculation less attractive as concurrency increases. The useful lesson for AR is separate measured profiles for interactive response and busy worker pools, not a global speculative-decoding switch. [Configuration and benchmark conditions](https://github.com/syv-ai/HyperQwen).

## Useful options to retain without installing them all

| Option | Disposition |
| --- | --- |
| **XeStrata** | Keep for broader/mixed-vendor hardware coverage after Strata. Our available machine is NVIDIA-only, so this is not the first comparative spend. Linux/SYCL and exact device/backend compatibility need qualification. [Source](https://github.com/MistVVK/XeStrata). |
| **ExLlamaV3 + TabbyAPI** | Retain the original plan's alternative weight-format and consumer multi-GPU lane. EXL3, cache quantization, batching and CPU offload are relevant, but add another model format and serving integration. Evaluate when those offer a demonstrated benefit. [Source](https://github.com/turboderp-org/exllamav3). |
| **KTransformers / KT-Kernel** | Retain for CPU/GPU MoE scheduling, particularly RAM-rich machines. AVX2 support now means AMX is not universally required; performance and memory still depend on the selected model/backend. Do not confuse old Windows support with qualification of the current SGLang-based serving path. [Source](https://github.com/kvcache-ai/ktransformers), [AVX2 guide](https://github.com/kvcache-ai/ktransformers/blob/main/doc/en/kt-kernel/AVX2-Tutorial.md). |
| **ik_llama.cpp** | Retain for a demonstrated CPU/offload or quantization gap. Expert reduction changes model computation and must be evaluated separately from relocating unchanged experts. [Source](https://github.com/ikawrakow/ik_llama.cpp). |
| **Stock llama.cpp DFlash2/MTP/prompt lookup** | Inspect current supported controls before adding a fork just for speculative decoding. Upstream already contains DFlash2 model code. A compatible target/draft pair and exact binary still need testing; this does not qualify AR's currently pinned package automatically. [Upstream code](https://github.com/ggml-org/llama.cpp/blob/master/src/models/dflash.cpp). |
| **llama.cpp dynamic expert cache proposals** | Watch upstream convergence. PR #27861 was still open and unmerged when checked; do not describe its flags as delivered stock functionality. [PR](https://github.com/ggml-org/llama.cpp/pull/27861), [saved state](artifacts/maintenance/local-inference-methods-research-20261011/llama-expert-cache-pr-state.json). |

DeepGEMM-Ascend and LittleBit retain the original plan's hardware/research dispositions. No new evidence here justifies installing Ascend kernels on NVIDIA or starting a model-training project.

## Keep the method separate from the engine

1. **Weight compression** makes the resident model smaller, potentially changing quality. A different fine-tune is a different model as well.
2. **KV compression** makes attention history cheaper. Recurrent state, workspaces, graph capture and temporary prefill buffers still cost memory.
3. **Speculative decoding** spends extra draft/state resources to accelerate accepted target output. Matching verification/sampling and actual draft acceptance matter; gains can reverse with long context or higher concurrency.
4. **Expert offload/caching** helps large MoE weights use CPU/RAM/GPU bandwidth. It does not make dense Qwen 27B into a sparse model.
5. **Batching and prefix/state reuse** improve pool throughput and repeated agent turns. Shared-cache capacity must not be advertised as reserved context for every lane.

These distinctions are why AR should retain a few optional implementations and select measured profiles, rather than pile every feature into one load. Backend automatic sizing remains subordinate to AR's admitted resource ceilings.

## Bounded execution plan

### A. Preflight once per shortlisted runtime

- Compare exact architecture, weights, parser/tool API, driver/ABI, cache and context semantics. Prefer a compatible prebuilt package; build the inference library only when necessary.
- Check compatible release identity and dependency/license requirements. Bind test results to that exact engine, model, cache and draft configuration.
- Establish current available host/WSL RAM, GPU free memory and disk space; count startup/pinned-memory peaks, not just steady GPU weights. Keep desktop headroom and CPU/build limits.
- Reuse existing weights where actually compatible. Acquire every new model/draft through visible AR Model Hub search/review/download. A format that Model Hub cannot yet represent is a concrete integration gap to fix before acquisition, not permission for a hidden downloader.
- Do not run vendor quick-start installers that change unrelated CLI profiles, download unreviewed alternate weights, or auto-expand host/disk caches.

### B. Execute the three first-wave lanes serially

1. **Strata:** select a fitting model/quant without silently substituting a pruned model. Run one bounded tool task; then two concurrent requests and a two-GPU comparison only if the first result and headroom justify it. If even cold peak does not fit, record the refusal and continue the other lanes.
2. **NInfer-3090:** one dense-27B request, then two/four workers where memory permits. Compare original-model-derived weights with our baseline honestly; do not imply bit-identical weight quality. Verify actual shared pool occupancy and cancellation.
3. **One cache challenger:** prefer existing compatible GGUF, compare ordinary cache against a moderate compressed-cache configuration at the same workload. Inspect BeeLlama and llamAmpere first, but do not build and fully benchmark both without a distinct reason.

Start at useful 16K/32K occupied prompts, then extend a passing configuration. Do not jump directly to the maximum advertised window. For the 3060, current desktop usage is part of the admission calculation; a published near-full 12 GiB profile is not safe here by default.

### C. Measure outcomes users actually need

Use the existing frozen tool/read/edit fixtures where valid. Include one small real coding task with a pre-frozen oracle and independent review, plus a concurrent wave with different source facts per worker. Do not accept a marker-only response as full coding qualification.

Record actual prompt and output tokens per request, correctness, tool/JSON validity, successful completion time, time to first token, aggregate throughput, cold/warm conditions, host CPU/RAM and per-GPU peaks. Include a follow-up with shared history to measure useful prefix reuse. Check cancel/stop and owned cleanup once for each materially different runtime lifecycle.

Reject a faster configuration if it introduces unsupported claims, wrong edits, severe repetition, unstable context behavior or host unresponsiveness. Stop tuning a losing profile after one explained correction; do not spend days chasing a headline. Repeat a successful test only after a relevant change or an unresolved measurement concern.

### D. Promote selectively

Only passing options gain AR controls and qualified profile labels. Expose effective settings through the existing fleet/resource services, with the same manual and chat paths. Keep experimental options visibly experimental and preserve known-good binaries referenced by saved work.

Then decide whether **HyperQwen** warrants a separate busy-pool comparison or **FreeToken** warrants a smaller-MoE offload comparison. Existing vLLM/SGLang and Ornith DFlash successes are baselines, not new discoveries to rerun unchanged.

## Self-review / limits of this research

- Verified primary-source provenance and saved 12 repository README snapshots at exact commits, plus 10 supporting files and the upstream PR state. No social benchmark was promoted into an AR result.
- Corrected misleading combinations: large single-request context versus many shallow lanes; 3090 versus 3090 Ti/newer GPUs; modified Swift weights versus the existing Qwen; multi-GPU feature code versus physical multi-GPU qualification.
- Kept model quality, cache statistical quality and tool-task success separate. No universal winner or guaranteed speedup is claimed.
- No production code, sealed C956 evidence, credentials, installed engines, running models or app settings changed. Research documents need no app test suite.
- This is a finite next-test proposal. Missing hardware and failed headroom checks receive explicit dispositions rather than indefinite investigation.
