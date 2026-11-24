# Agent Rocko: adaptive local inference operation

**C891 · Planning and research, 2026-10-10 UTC. No new runtime build, installation, model download or benchmark in this receipt.**

## 1. Objective and finish rule

Make AR choose, explain and operate a useful local model pool on the hardware a user actually has: CPU-only and modest GPUs through large multi-GPU machines. Optimize **correctly completed work per unit of time**, subject to an explicit quality floor and a responsive host. Large context and many concurrent agents are valuable only when the model can use the context, each request receives its promised budget, and the machine remains usable.

The user's rule is **“Speed is King, Quality is God.”** For this operation that means: quality/resource gates first, then choose the fastest qualifying configuration. A 100-token/s model that repeatedly produces malformed edits is worse than a slower model that completes the task. A 128K advertised pool is not four guaranteed 128K agents.

This is the next operation after [the creative closeout C890](2026-10-10-CREATIVE-CAPABILITIES-AFTER-OP-REPORT.md). Creative work stays closed out; its shared resource/recovery findings are dependencies only where they affect local inference. The wider harness research is background, not authorization to reopen unrelated features.

**A finite completion target:** a current inventory; safe runtime lifecycle/update handling; a small qualified engine set; measured profiles for the available 3090/3060 machine; capability-driven routing and admission; realistic local worker demonstrations; visible UI controls; and an explicit disposition for every candidate below. Hardware not available here must remain untested, rather than be awarded a universal pass. Research candidates may be rejected or deferred with evidence; they need not all become installed dependencies.

## 2. What we already have and should preserve

Read [C421–C422 readiness](2026-10-03-LOCAL-INFERENCE-READINESS.md), [C423–C425 vLLM work](2026-10-03-LOCAL-VLLM-RUNTIME-TESTS.md), then **[C426–C428 audit fixes and corrected live result](2026-10-03-LOCAL-ENGINE-AUDIT-FIXES.md)**. The last report supersedes older plugin-contaminated vLLM qualification and the original “not yet run” status.

### Recorded AR baseline, not a fresh installed-state survey

| Runtime/component | Current source catalog target | Existing evidence / important limit |
| --- | --- | --- |
| Stock llama.cpp CPU | `0.3.0-dev+b10621`, `c1d0e7a004015f23bc0233470b747b596f29b264` | Qualified CPU package; not exercised in the October local-engine GPU slice |
| Stock llama.cpp CUDA | same source, `.cuda-sm86` package | Selected RTX 3090/3060 runs; this package is Ampere-specific, not a generic all-GPU delivery |
| Buun | `b10888.tq-cuda`, `2331c78d62d8c64a7ce2c63fd1652793e3b89d66` | Selected TurboQuant/TCQ/VBR; current AR qualification restricts compressed modes to one GPU; newer upstream codec/entry controls absent from this bundle |
| Rotor | `fc3d1b6566fa37be532e1153e11c35ceabc13f84` | Optional source-build metadata; pending AR qualification |
| Prism | `7529fdaaf99ffdc5ca71ace9c7409a56b27ad92f` | Optional source-build metadata; pending AR qualification; exact newer Bonsai/MTP compatibility must be checked |
| vLLM | `0.28.0+agentrocko.1`, reviewed wheel/dependency lock | Isolated native four-slot test passed; maintenance registration was not durable across immutable startup reconciliation |
| SGLang / Strata / ExLlamaV3 / ik_llama.cpp | no corresponding preset in the inspected six-entry AR catalog | Candidates, not installed or qualified by this plan |

`config/product/optional-components.json` and `inference-fleet-presets.json` are source targets. They do not prove what is currently loaded or installed. L01 must compare source, actual component state, binaries and effective runtime behavior once, without importing every heavyweight framework.

Earlier **Qwen3.8-27B Q4_K_M** observations:

| Configuration | Actual fixture | Recorded result |
| --- | --- | --- |
| Stock CUDA f16, 2×16K | about 6.9K input tokens/request | 15.9 s concurrent tool/marker phase; about 18,751 MiB total 3090 use |
| Buun turbo4, 4×16K | about 6.9K/request | 34.6 s; about 18,663 MiB total 3090 use |
| Buun VBR, 4×32K | about 20.9K/request, 2 GB KV target | 130.1 s; about 20,315 MiB total 3090 use |
| Stock CUDA f16, 3:1 layer split, 4×32K | same about 20.9K/request fixture | 96.6 s; about 18,659 MiB on 3090 plus 8,770 MiB on 3060 |

These are real tool-protocol checks, not whole coding-task or near-full-window qualification. Different input sizes are not directly comparable. GPU totals include existing allocations. Cold loads were minutes; warm loads were about 12–18 seconds in selected later cases. Do not describe warm file-cache results as cold performance.

The corrected **isolated vLLM** result used Qwen2.5-0.5B-Instruct, ordinary KV, prefix caching on, four configured 16K slots, 0.30 GPU utilization and an 8 GiB reservation: all four tool/marker pairs passed, 2.63 s call phase, roughly 150 s readiness, 7,631 MiB sampled 3090 total. The model was tiny and inputs were not near-full 16K. Earlier TurboQuant logs showed more token capacity but included vLLM-Omni patches and a wrong generated path; that is not an isolated TurboQuant quality pass.

Preserve the fixes already present: `VLLM_PLUGINS=""` for inference, physical-GPU utilization versus reservation checks, prefix caching on for new options, explicit false honored, checkpoint/shard validation, bounded Linux verification reuse, and stable model-content/transport identity. Do not reapply TQ's old vLLM source patches over a newer native implementation.

## 3. TQ Server findings to adapt

Donor root: `E:/linux/template/app/apps/TQ_Server`. Read only for this planning pass; no donor credentials, databases or installed state were copied.

The maintained [local worker qualification](../linux/template/app/apps/TQ_Server/docs/local_worker_model_qualification.md) records July 2026 trials, not current AR qualification:

- Bonsai 27B **AWQ/vLLM** completed the coding fixture, but its direct-answer behavior had limitations.
- Bonsai 27B **Q2 GGUF** was faster/smaller yet failed the longer repair and exhausted reasoning output. It is not interchangeable with the AWQ result.
- Qwen Q3, Ornith 9B and Nanbeige variants had different useful roles and failure modes. Tool parsing, reasoning budget and runtime configuration materially affected outcomes.
- The document explicitly treats role ratings as defaults from observed behavior, not model-name routing rules.

**I did not find evidence in the inspected AR catalog/reports or maintained TQ qualification document that the exact `sudoingx/Ternary-Bonsai-2-27B-PTQ1_0-MTP-GGUF` revision was tested.** The older Bonsai AWQ/Q2 trials are different artifacts. L01 checks the bounded actual model/evidence inventory before downloading anything again; absence from these documents is not proof it never existed elsewhere.

Useful donor entry points:

| Donor area | What to inspect/adapt | What not to copy blindly |
| --- | --- | --- |
| `llama/services.py`, `llama/models.py` | runtime paths, model selection, ready-state preflight | shell-command construction or donor-global process ownership |
| `llama/updates.py` | explicit upstream checks, cached/background discovery, per-fork build paths/status | updating an active executable in place or unconstrained `-j` builds |
| `vllm_services/models.py`, `services.py` | model/placement/cache setup and resource facts | assumptions tied to old Torch/vLLM/attention architectures |
| `vllm_services/updates.py`, `turboquant/` | historical quantization experiments and failures | old patch-reapplication workflow where current vLLM supplies native controls |
| `docs/local_worker_model_qualification.md` | frozen behavioral tasks, exact output/tool checks and role limits | historical ratings as present-day guarantees |
| `docs/native_orchestrator_worker_reviewer_loop.md` | failed-action recovery, stop rules, bounded delegation | adopting an entire second scheduler/harness |

The [TQ research index](side_auditor/2026-09-27-tq-research-development-artifact-index.md) remains useful navigation. AR's existing broker, fleet and model identity contracts are the target architecture.

## 4. Current upstream research and candidate decisions

These are **research observations and proposed trials, not AR benchmark results**. Public documentation snapshots and observed upstream refs are in [upstream-index.json](artifacts/maintenance/local-inference-planning-20261010/upstream-index.json). Moving branches can change between retrievals; every build must pin its own exact source/dependency identity.

### Keep a small core, add engines only for a distinct measured benefit

| Candidate | Why it matters | Initial decision |
| --- | --- | --- |
| Current stock llama.cpp | Broad GGUF baseline; batching, CPU/GPU placement, quantized cache, speculative and newer expert-cache controls overlap fork features | Refresh and qualify first; compare actual binary flags/readback with AR's narrower current compiler |
| Current Buun | Adaptive VBR with quality floors and cache codecs may improve long-context density; upstream changed substantially from AR's bundle | Keep as main compressed-KV challenger; pin floor and actual memory, test whether its gain survives real tasks |
| Rotor | Potential distinct cache/quantization implementation | First inspect branch diff and executable help: current README is largely generic, so it does not establish the exact Rotor controls. Build only for a unique supported model/benefit absent from retained runtimes |
| Prism / sudoingX Bonsai branch | Exact ternary formats and MTP kernels for the user-named small-footprint 27B | Priority optional native candidate; prove exact format/head/kernel compatibility, then quality and memory |
| vLLM | Existing isolated baseline; batching/prefix reuse and safetensors ecosystem | Finish durable lifecycle and one useful worker model; do not repeat tiny protocol success as if it proves 27B competence |
| SGLang | Alternative scheduler, radix/hierarchical caching, speculative methods and structured/tool outputs | One bounded comparison against vLLM on the same compatible model; integrate fully only if it wins a material workload or supplies a required missing capability |
| Strata | Specialized large-MoE serving using GPU/host resources; possible higher-capability role on consumer hardware | Experimental lane after headroom review; never accept desktop freezing as normal AR behavior |
| ExLlamaV3 | EXL3 and 2–8-bit cache, dynamic batching and consumer multi-GPU focus | Secondary challenger if core engines leave a demonstrated density/latency gap |
| ik_llama.cpp | CPU/CUDA-oriented quantization and CPU/MoE-offload optimizations | Secondary for a measured CPU/offload bottleneck; inspect warnings and exact architecture support before building |

Sources: [stock server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [Buun](https://github.com/spiritbuun/buun-llama-cpp), [Rotor branch](https://github.com/johndpope/llama-cpp-turboquant/tree/feature/planarquant-kv-cache), [Prism](https://github.com/PrismML-Eng/llama.cpp/tree/prism), [SGLang speculative controls](https://docs.sglang.io/docs/advanced_features/speculative_decoding), [ExLlamaV3](https://github.com/turboderp-org/exllamav3), [ik_llama.cpp](https://github.com/ikawrakow/ik_llama.cpp).

AR currently exposes fewer llama cache types and no explicit typed speculative/MTP controls in `inference_model_contracts.py`. New upstream support is not automatically wired into AR. Do not solve this with an unrestricted arbitrary-flags box; add only validated settings supported by the selected runtime identity, then verify effective values.

### The specific models/projects requested

**Bonsai PTQ1_0+MTP:** the author's card describes an approximately 7 GB file including its MTP head, served by a Prism-compatible runtime; the optimized `bonsai2` branch changes kernel performance. The card reports 3060 improvements but also smaller gains at deeply filled context and a worse result with too many draft tokens. Those are author measurements, not ours. First compare that exact file with MTP off/on on a compatible pinned build; then compare completed-task quality against our Qwen27B anchor. Hugging Face's generic “use this model” snippets are not proof stock llama/vLLM supports the custom format. [Model card](https://huggingface.co/sudoingx/Ternary-Bonsai-2-27B-PTQ1_0-MTP-GGUF).

**Ornith-1.5-DFlash:** these repositories are **draft models paired with their matching full target**, not standalone 0.4B/1B assistants. Start with the 9B target plus matching draft if exact quantization/kernel support and total memory fit; consider the 35B-A3B pair afterward. Three billion active parameters do not mean only 3B weights must be stored. The 35B card supplies vLLM/SGLang recipes, but that alone does not prove Ampere, quantized-target or AR compatibility. Compare target alone with target+draft at identical prompts, sampling and concurrency. Record draft acceptance and extra memory. [Collection](https://huggingface.co/collections/ornith-ai/ornith-15-dflash), [9B pair](https://huggingface.co/ornith-ai/Ornith-1.5-9B-DFlash), [35B pair](https://huggingface.co/ornith-ai/Ornith-1.5-35B-A3B-DFlash).

**Strata:** current documentation targets Qwen3.8-Flash-Next with GPU/host expert caching and optional image input. Its README acknowledges large RAM use and potentially unresponsive startup; do not copy that behavior into AR. Its batching guide says extra slots consume expert-cache capacity and can slow small-GPU requests; reported effective serving slots must be read back. Evaluate it as a possible higher-role model, not an automatic high-concurrency default. Start with one admitted load/request only after checking weights, pinned RAM, cache and cold peak. [Project](https://github.com/Niko1221/Strata), [batching guide](https://github.com/Niko1221/Strata/blob/main/docs/BATCHING.md).

**DeepGEMM-Ascend:** a Huawei Ascend NPU kernel library, validated upstream on Ascend 950/CANN, not a model-serving engine or RTX3090 kernel package. Keep it on the future hardware-backend map. Do not install it on this NVIDIA machine hoping to improve inference. Any Ascend support needs its actual hardware, serving integration and dependencies. [Official project](https://github.com/deepseek-ai/DeepGEMM-Ascend).

**arXiv 2506.13771 / LittleBit:** sub-1-bit weight compression by latent factorization/QAT, with a later LittleBit-2 initialization refinement. It is research/training code, not a general switch to enable on existing GGUF files. The repository's CC BY-NC 4.0 license and older reproduction stack need separate evaluation before distribution. Keep as research-only unless there is a compatible ready checkpoint, usable serving path and clear role-quality win; do not start a training project inside this serving operation. [Paper](https://arxiv.org/abs/2506.13771), [official implementation](https://github.com/SamsungLabs/LittleBit).

### Important overlap conclusion

We do **not** need every fork installed by default. Stock plus one justified compressed-KV fork, one throughput engine and a format-specific ternary option is a sensible starting set. SGLang and Strata get explicit trials rather than automatic permanent inclusion. Retire duplicate selections only after compatibility, performance and saved-run references are accounted for; do not delete old qualified binaries still referenced by active/saved work.

## 5. Dynamic behavior AR should provide

### Discover → propose → admit → observe → adjust

1. **Discover hardware:** GPU vendor/model/UUID/architecture, real free memory, peer/interconnect topology, CPU physical/logical cores, NUMA where relevant, available host/WSL memory, swap/pressure and storage. Physical RAM is not all available RAM. Mixed 3090/3060 capacity is not one homogeneous 36 GB device.
2. **Discover exact serving capability:** binary/package/hash, model weights/quantization/head/projector, chat/reasoning/tool parser, attention architecture, context semantics, cache mode, draft requirements and actual parallelism. `--help` is evidence of options, not quality qualification.
3. **Propose a few feasible profiles:** responsive interactive use, balanced worker pool, or throughput priority. Show model/context-per-request/concurrency, expected memory, quality qualification and startup cost. Expert overrides remain available and validated; do not force hidden model-name heuristics.
4. **Admit with existing resource authority:** account for resident weights, KV and recurrent state, draft model, compute/prefill buffers, graph capture, tokenizer/helper processes, pinned host RAM and cold-load transients. Preserve user/desktop headroom and reserve atomically.
5. **Read back effective configuration:** never report four slots or 32K each when an engine silently fits fewer slots or uses one shared cache. A changed effective setting invalidates the claimed profile until reconciled.
6. **Adapt boundedly:** reduce new admissions when pressure/latency increases; recover slowly after sustained headroom. Avoid load/unload oscillation. Queue, cancel or offer an explicit smaller profile when work cannot fit. Do not shrink active context, discard evidence, change precision or replace a model under a saved run without its established transition rules.

Build on `global_resource_broker.py`, `system_resource_observer.py`, `host_resource_pressure.py`, `inference_model_fleet.py` and `resource_concurrency_tuning.py`. The latter already has evidence-based recommendations and a bounded controller; inspect its live integration before inventing another tuner. No unbounded online learning of unsafe settings.

### Memory and CPU rules

- Cache compression, weight quantization, prefix reuse, speculative decoding, offload and batching are separate axes. Establish a baseline and change one meaningful axis at a time.
- Include real per-request input, schemas/tool results and reply reserve. Large model metadata limits are not actual usable prompt space. Hybrid/recurrent models need architecture-specific state accounting; one KV formula cannot describe every model.
- Quantization floors are quality policy. No silent descent to the lowest cache tier solely to show a larger context number.
- Prefix caching needs exact model/tokenizer/template/position/adapter compatibility and appropriate owner/tenant isolation; never expose another conversation's text or restore incompatible cache state.
- One shared loaded model usually avoids duplicated weights; separate processes may isolate latency or suit different models. Test both topologies where memory permits. Four 27B replicas are not the default on 24 GB VRAM.
- Default CPU use must leave the UI/desktop responsive. Thread limits, affinity and priority are useful but not hard CPU/RAM quotas. Evaluate available OS containment before claiming hard caps; retain fail-closed pressure checks.
- Fix the known process-group recovery binding from creative **CA01 / SA-C887-NATIVE-RECOVERY-GROUP-01** before crash-recovery qualification here. Preserve unknown-child holds and original failure evidence.
- Cache cleanup is ownership/reference aware: bound temporary downloads, failed conversions, compile/kernel caches and inactive runtime generations; preserve model/project references and user assets. No broad cache purge, global WSL shutdown or deletion workaround after a policy rejection.

### Role selection and real quality

Qualify the exact model + quantization + runtime + parser/template + relevant context/cache profile. Useful roles may differ: extraction/read-only worker, coder, planner, reviewer, orchestrator. Qwen27B remains a serious anchor, not a hard-coded ceiling or an assumed failure. Smaller/newer models may earn roles; larger ones must still pass.

A local-only pool should work when its capabilities suffice. Hosted/CLI help remains optional and visible. A timeout, output-budget exhaustion and malformed tool call are distinct; recovery must not repeatedly route to the same failed underlying weights under a new alias. Shared target/draft and multi-load identities must not count as independent reviewers.

## 6. Hardware and deployment tiers

| Tier | Intended approach | What can be proved here |
| --- | --- | --- |
| CPU-only / little VRAM | Smaller compatible GGUF, conservative CPU threads, short useful contexts and queued workers; offload where beneficial | Bounded CPU run possible; not every CPU ISA or laptop |
| 8–12 GB GPU | Fit useful small/medium model or qualified low-bit model; increase context/slots only after quality and headroom | Real 3060 path available; restricting a larger card is not an exact emulation of an 8 GB device |
| 16–24 GB GPU | Qwen27B anchor or smaller concurrent pool; selected compressed KV/ternary/speculation | Real 3090; 16 GB-specific hardware remains untested unless supplied |
| Mixed multi-GPU | Compare one split model versus separate smaller pools, accounting for slow links and unequal capacity | Actual 3090+3060, topology to be observed rather than assumed NVLink |
| Large homogeneous multi-GPU | Tensor/data/pipeline/expert parallel only where backend/model support and links justify it | Configuration/schema tests here; actual performance requires that hardware |
| AMD/Intel/unified memory | Hardware-specific backend/package and fallback; preserve vendor-neutral planner | Candidate/source support only; no native validation on absent hardware |
| Ascend | Separate supported NPU serving stack, not CUDA substitution | Research-only lead from DeepGEMM-Ascend |

Single-node hardware adaptation is core scope. Cross-machine distributed serving is a later conditional tier, not an extra cluster project required to complete this operation.

## 7. Work blocks and acceptance

Status values: `planned`, `in_progress`, `source_verified`, `live_verified`, `delivery_verified`, `deferred`, `rejected`, `blocked_external`. A planning review is not `live_verified`. Keep the item register and receipt IDs current after each coherent block.

| ID | Block / dependency | Work | Completion evidence |
| --- | --- | --- | --- |
| L01 | Inventory and baseline · first | Reconcile source catalog, installed runtime/package/actual flags, model fingerprints, TQ trials and old AR results; verify exact Bonsai artifact presence; record hardware/topology and current headroom | One indexed inventory distinguishing present/qualified/loaded; no duplicate acquisition, no heavyweight imports just to list packages |
| L02 | Resource/recovery foundation · L01 | Review existing tuner integration; fix proven admission/cleanup gaps including native process-group identity; account for cold/prefill/draft/pinned RAM and bounded CPU | Meaningful regression and one bounded pressure/cancel/recovery exercise; no stale lease/unsafe unknown-child release or system saturation |
| L03 | Current stock/Buun and update lifecycle · L01–L02 | Diff new features against pinned versions; build only necessary targets with CPU/RAM limits; typed options, effective readback, staged upgrade/rollback | Correct prompt/tools/context, no silent profile changes, old active binary retained until drain; one restart/rollback check |
| L04 | Context/concurrency profiles · L02–L03 | Anchor quality and filled-context tests; shared slots versus isolated processes; one/two GPUs; useful cache floor and scheduling | Small Pareto set of quality-qualified profiles with latency/throughput/resource evidence, not a full Cartesian benchmark |
| L05 | Bonsai PTQ1_0 + MTP · L02–L04 | Exact required kernel/head; MTP off/on; compare role quality with Qwen anchor; 3060 and then pool suitability if promising | Correct real tool/edit task and long-context result, draft acceptance, no incorrect target/hash identity or inflated context claim |
| L06 | Durable vLLM · L01–L02 | Resolve immutable selection/component lifecycle correctly; retain isolated plugin policy; qualify one useful compatible quantized model and batching | Installed selection survives normal restart without maintenance workaround; normal UI plan/load/run/stop; useful task and resource results |
| L07 | SGLang + Ornith DFlash · L04/L06 or isolated compatible target | Baseline matching target, then draft; SGLang comparison only on compatible dependencies and hardware | One successful target task/protocol path, same-workload comparison and clear keep/defer decision; no shared-Python breakage |
| L08 | Strata and optional challengers · L02/L04 | Metadata/dependency/host-memory preflight; one Strata experiment if feasible; ExLlama/ik/Rotor only for a distinct gap | Useful quality or capacity win under responsive-host limits, otherwise documented rejection/defer; no mass runtime install |
| L09 | Dynamic recommendations and fleet routing · L04 onward | Use measured profile identity/capability, readable tradeoffs, admission hysteresis, fair queues and cancellation; integrate existing controller rather than duplicate it | Hardware-pressure changes reduce future concurrency and recover stably; truthful per-request budgets and role routing |
| L10 | Real agents and UI · L05–L09 applicable paths | Minimal-prompt repair, parallel read/coding work, a review with a planted defect, and small local orchestration; UI install/search/load/queue/stop/update/recovery | End-to-end results with frozen expected behavior, no hidden operator repair; visible actual state and cleanup; assisted outcomes labelled |
| L11 | Cold/warm efficiency and portability · alongside selected paths | Attribute imports/checkpoint verify/transfer/JIT separately; reuse reviewed immutable content; bounded persistent caches and package generations | Measured improvement at one real bottleneck, exact content integrity, no duplicate model storage or leaked resources; no unsupported speed guarantee |
| L12 | Final disposition and handoff · all applicable blocks | Record each engine/model/candidate, tested hardware/roles, update policy, caveats and next steps; self-audit shared-boundary changes | Source/live/delivery states separate; no remaining unexplained failure; unsupported hardware/research explicitly bounded; stop |

**Recommended execution order:** L01 → L02 → a current stock/Buun baseline (L03/L04) → Bonsai trial (L05) and durable vLLM (L06) → Ornith/SGLang (L07) → the bounded Strata trial (L08), integrating recommendations/UI as profiles earn qualification. Do not delay all useful local-worker work until every optional experiment is complete.

Related independent research can be gathered in a block, but avoid simultaneous heavy builds/loads. The user wants efficient grouped slices and self-audit, not a handoff after every small edit.

## 8. Efficient test design

### Fixed tasks, then a small adaptive matrix

Use existing known model files and behavioral fixtures first. For new acquisitions, use AR's Model Hub UI search/info/review/download and normal content verification. Account for target+draft/projector rather than just the small auxiliary file. No automatic multi-hundred-GB download campaign.

1. **Preflight:** file/format/head completeness, source/license/ABI/CUDA/architecture compatibility, parser/template and memory estimate. Fail before loading when impossible; record why, do not repeat unchanged.
2. **Cheap protocol gate:** exact tool call, real file/path argument, constrained JSON, tool-result continuation and one finite response. Check reasoning/final separation and cancellation. These tests admit a candidate to task trials; they do not rate intelligence by themselves.
3. **Anchor task gate:** small code repair with meaningful frozen tests, evidence-based review with one planted error, extraction from a real long source and one ambiguous request. Keep comparable user instructions and do not give one model the answer in its setup.
4. **Context gate:** exercise actual occupied 16K/32K contexts first; then 64K or higher only when a useful profile fits. Put required facts/actions at varied positions and combine retrieval with tool work. Preserve enough output reserve; do not mistake configured maximum or empty allocations for tested occupancy.
5. **Concurrency gate:** begin with 1, 2 and 4 slots on the anchor. Test independent prefixes and a shared-prefix follow-up separately. Then compare only the best feasible topology/cache candidates; 8+ slots belongs to a sufficiently small model or larger rig, not a default promise.
6. **Agent gate:** one minimal-prompt repair through AR's real fleet, one concurrent assignment and one independent review/finish. Test a local orchestrator only after worker competence, with honest fallback and no disguised CLI/operator rescue.

For the initial matrix use at most **six materially different configurations** before choosing what deserves expansion. Cache/model changes warrant relevant tests; unchanged successful cases do not. Repeat a condition only for a failure, a noisy/tied result, a new implementation change or an explicit statistical question. Avoid endurance runs and every-model × every-cache × every-context × every-slot combinations.

### Metrics that matter

Record readiness/cold load, warm reuse, queue wait, time to first token, prefill and decode separately; accepted target tokens versus proposed draft tokens; task wall time; each request's latency and aggregate completed-task throughput. Record prompt/reply/actual occupied context, peak per-process and whole relevant GPU/host memory, CPU/thread use, cancellation-to-release and retained cache/disk growth.

Use consistent sampling/seed where supported, exact fingerprints and the same work for comparisons. A tiny sample reports raw values/range, not convincing p95/p99 claims. Report repeated prompt billing counters separately from unique context. Faster decoder tokens do not necessarily mean a faster agent loop.

**Promotion rule:** no deterministic correctness, permission, resource or cleanup regression; pass the frozen task requirements; show a repeatable material speed/capacity benefit. For planning, treat roughly 10% speed difference as an investigation threshold, not statistical certainty or a universal acceptance rule. A capacity-only gain is worthwhile if its latency remains usable and its quality passes. Reject dominated configurations rather than polishing them indefinitely.

### Avoid another long loop

- Freeze the current question and stop condition before each expensive run.
- Reuse a loaded model for the bounded related cases when safe; do not pay cold-start cost for each tiny assertion.
- No unlimited retries after timeout/OOM/malformed output. Diagnose once; retry after a material fix/configuration change and preserve both outcomes.
- Build reusable binaries once per pinned compiler/architecture feature set. Bound build parallelism by host RAM/CPU headroom; no `-j all cores` on a busy desktop.
- Use exact artifact references and incremental evidence, not repeated full database exports.
- Self-audit after resource/lifecycle changes, new runtime integration and final promotion: shared callers, saved-run identity, cancellation, effective limits, truthful UI and dependency isolation.
- UI work is checked through AR's browser tool with one visible browser; screenshots only where visuals add evidence. No need to replay all old UI tests after a pure metadata research change.

## 9. Updates, dependency isolation and portability

Upstream discovery can be dynamic; **activation must be deliberate and qualified**. Show installed versus available commit/version and capability differences. Stage a pinned build/wheel, test its minimal contract and selected model, drain owned work, switch atomically and retain rollback. An upstream update invalidates only affected qualification profiles; do not erase unrelated evidence or silently change an active saved run.

Native builds should use a hardware/backend package matrix instead of distributing the current sm86 binary as universal. Python engines need exact Python/Torch/CUDA/wheel/attention dependency closure. Prefer a compatible prebuilt artifact, but some packages/kernels compile or JIT despite a pip install. If SGLang/Strata/LittleBit requires an incompatible stack, use an optional component-owned environment or decline the candidate; never repair it by upgrading AR's shared creative dependencies in place. This isolation decision must fit AR's existing component lifecycle before implementation.

Keep weights shared by verified content identity; give incompatible runtime/kernel caches versioned portable namespaces. Cap caches and prune only unreferenced, owned generations. Show download, build, verification, loading and warm-reuse stages honestly in the UI. Do not use timestamp-only verification shortcuts, missing-plugin assumptions or fake component installation records.

The user's “may have to build” makes optional inference-engine builds part of the proposed work. A whole AR package/rootfs replacement, native application activation or broad dependency migration remains a separately reviewable delivery step. L06 should identify the smallest correct durable path before invoking a long delivery operation; a source-only workaround is not a completed installed vLLM feature.

## 10. Files, tracking and next action

Primary AR source map:

- `src/agent_rocko/inference_model_contracts.py` — validated load options, per-request context and launch compilation.
- `inference_model_resolution.py`, `inference_model_worker.py`, `inference_model_fleet.py`, `inference_fleet_status.py` — exact content/runtime resolution, launch, lifecycle and state.
- `inference_team_specs.py`, `inference_team_adoption.py`, `inference_fleet_presets.py` — fleet roles and route adoption.
- `global_resource_broker.py`, `resource_governed_native_process.py`, `resource_concurrency_tuning.py`, `system_resource_observer.py`, `host_resource_pressure.py` — shared admission, process/recovery and measured scheduling.
- `preinstalled_vllm.py`, `packaging/linux/register_preinstalled_vllm.py` — historical qualified registration and its explicit durability boundary, not a general install workaround.
- `config/product/optional-components.json`, `config/product/component-locks/`, `config/product/inference-fleet-presets.json`, `packaging/linux/requirements/` — versioned packages and dependency targets.
- `tests/foundation/test_inference_*`, `test_local_engine_audit_fixes.py`, `test_preinstalled_vllm.py`, `test_vllm_native_cache_controls.py`, `test_resource_concurrency_tuning.py` — existing targeted test entry points; inspect shared caller tests before choosing a subset.

Unqualified hardware/role/model cells stay visible. Each work block gets status, current receipt, changed source, source/live/delivery evidence and next action in [work-items.json](artifacts/maintenance/local-inference-planning-20261010/work-items.json). Candidate disposition lives in [candidate-register.json](artifacts/maintenance/local-inference-planning-20261010/candidate-register.json). Update through new receipts; preserve sealed snapshots.

Current research has already found a sensible direction. **The first execution slice is L01/L02 plus the minimum stock/Buun refresh needed for an honest current baseline.** It should answer what is present, what the machine can safely admit, what the runtime really provides, and what one competent local worker completes. Then Bonsai and vLLM/DFlash comparisons can answer whether more concurrency/context produces more good work.
