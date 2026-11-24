# Local inference candidate comparison

**Finite candidate wave closed through C972.** Every shortlisted item has a measured trial or an explicit compatibility/resource/research disposition. Closed does not mean every engine passed or is installed. [Current status](2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md) distinguishes the existing eight managed options from private candidates; [itemized results](artifacts/maintenance/local-inference-all-candidates-20261011/progress.json) preserve failures.

## Results

| Candidate/profile | What actually passed | Measured constraint or tradeoff | Current disposition |
| --- | --- | --- | --- |
| llamAmpere v0.5.1, dense Qwen 27B, SJ-KVaRN4/4 | Four concurrent source/tool tasks, about 26.2K actual input tokens each, all correct | 19,388MiB sampled GPU peak; 226s startup. Configured 4 x 32K is not proof of four continuously resident full 32K histories | Strong deep-context candidate; private qualification, not installed AR delivery |
| BeeLlama 0.4.7, Qwen3-8B, Q8 cache | Four concurrent source/tool tasks, about 26K input each, all correct | 15,090MiB peak; 100s startup | Useful conventional-cache reference for this model |
| BeeLlama 0.4.7, same model, KVarN5/4 with 1,024-token exact tail | Same four-task oracle, all correct | 11,430MiB peak, 3,660 MiB below Q8; all four final calls slower in this sample | More context capacity at a latency cost; no universal winner |
| NInfer-3090 ashalliants, prepared dense27B | Two-slot baseline correct; deeper four-slot run3/4 | Deep peak18,362MiB. One wrong arithmetic answer. A correct real one-line edit passed 6 frozen tests only after an operator fixed the test helper's interpreter path | Promising specialized runtime; deeper quality mixed; model-observed coding-test completion not proven |
| ExLlamaV3/Tabby, prepared dense27B | Two source/tool tasks at about 6K input each, both correct | 12,224MiB peak; 572s startup. Different weight format/quantization from GGUF | Attractive measured memory use; long-context extension and managed delivery unproven |
| HyperQwen overlay, prepared W4A16 dense27B | Two source/tool tasks at 5,976 input tokens each, both correct | 21,194MiB peak; 584s startup; final calls 82s. This conservative eager/BF16-cache profile is not upstream's graph/FP8 throughput configuration | Compatibility pass; no high-throughput recommendation from this run |
| Stock b11429, Qwen 27B/Q8, no speculation | Two source/tool tasks, both correct; exact 640-token copy passes | 17,932MiB peak; copy 18.41s;246s startup | Private stock reference |
| Same stock/model, MTP | Two source/tool tasks, both correct; identical copy passes | 19,230MiB peak; copy 9.81s;236s startup | Useful speculation result for this workload, with extra memory |
| Same stock/model, DFlash2 draft | Structured tool protocol valid; only 1/2 source answers correct; identical copy passes | 21,676MiB peak; copy 6.79s;252s startup | Faster copy does not qualify reliable agent work; preserve mixed result |
| Stock b11429 prompt lookup, Qwen3-8B/Q8 | Two strict source/tool tasks pass; exact 601-token copy passes | Copy 1.02s versus baseline 5.61s; peak 7,375 MiB. Baseline exhausts 2,048 output tokens on initial tool calls | Finite useful result; different generated reasoning prevents a universal causal quality claim |
| Strata, large Qwen MoE | Server became ready | 862s startup; the first task crossed the retained host-memory floor and stopped safely | Unqualified on this resource profile; do not repeat unchanged or infer that the engine cannot work elsewhere |
| XeStrata | Build/help and three synthetic GPU execution paths completed | No numerical oracle, complete model task, mixed-vendor or multi-GPU proof | Backend smoke check only; not a model-quality pass |
| FreeToken, prepared NVFP4 MoE | No task calls: corrected load stopped at expert host-pinning refusal | Earlier dense-reader CUDA failure bypassed by private CPU staging; 3,007 MiB sampled GPU peak; clean stop after 524.69s | Unqualified on this profile. This is a startup failure, not a wrong model answer |
| KTransformers/KT-Kernel | No task calls: not ready within 900s after expert setup | Missing kernel/compiler/PATH setup corrected; NUMA-mask warning remains, cause unproven; 1,027 MiB sampled peak; clean stop | Unqualified on this profile. No further blind retry or model-quality conclusion |
| ik_llama.cpp, prepared Qwen MoE/Q8 | Two strict source/tool tasks pass, about 6K input each | Ready 274.54s; peak 19,589 MiB; final calls 15.35s/10.41s | Private pass after a port-only setup correction; original refusal preserved |
| Stock expert-cache proposal, prepared MoE | Cache-on: one strict source/tool task passes. Cache-off: first response times out at 240s | On peak 3,319 MiB, first 213.25s/final 167.96s; off peak 2,111 MiB. Eight cache slots per host-resident layer, not 8 GiB | Low VRAM but slow on this CPU; generated histories differ, so no causal speed/quality claim |
| DeepGEMM-Ascend | Hardware compatibility checked | Available GPUs are NVIDIA, not Ascend | Incompatible hardware disposition; no installation needed |
| LittleBit | Research/checkpoint applicability checked | No ready compatible serving checkpoint established | Research/training disposition; not a runtime toggle |

## How to interpret the measurements

- Every listed task pass requires the structured tool call and the correct source-dependent final answer. Marker-only output, HTTP200, successful loading or fast copying is insufficient.
- These are finite private experiments with pinned engine/model identities. They are not all AR-managed runtime presets, arbitrary coding benchmarks or full autonomous workflow qualifications.
- Logical prompt tokens describe model input. Physical timing-work counters can include reprocessing; Bee compressed continuation counters contain 96 additional processing tokens. Those counters are not a disjoint cache-hit calculation.
- Model weights, quantization, architecture and generated reasoning differ across candidates. The table is not a controlled global engine ranking. Even a two-profile comparison needs its exact workload and configuration stated.
- Peak figures are sampled GPU memory on this machine. CPU/RAM startup, temporary buffers, shared-host load and desktop headroom also constrain usable concurrency. A passing 6K prompt does not establish 16K/32K occupancy.
- The corrected experiments use AR's actual assistant-history representation. Earlier helpers replayed extra server reasoning fields. Those failed results remain visible but do not isolate a cache or model defect. Explicit final-output wording also changed in the corrected runs.

## Boundaries retained

Existing AR source options remain stock CPU/CUDA, Buun, Rotor, Prism, shared-environment vLLM, independent vLLM and SGLang. Their [earlier managed/manual/chat evidence](2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md) is separate from this new candidate wave. No whole app build or activation is authorized by these library trials.

Heavy builds and model trials run serially with bounded CPU use. Fresh host admission, memory margins and the runtime RAM floor remain enforced. Private exact completed-input cache advice is not a general shared-cache policy, an exclusive-ownership claim or guaranteed reclaimed RAM. Failed admission is reported as no launch, not a model failure.

Every new model/draft acquisition used the visible AR Model Hub path. No additional model downloads were made in C967-C969. The idle source UI was subsequently closed with zero active/queued downloads and zero app-owned work; models/state remain available.

## Practical shortlist and remaining boundaries

1. For this 3090's larger worker contexts, **llamAmpere SJ-KVaRN4/4** has the strongest new dense-27B evidence: four simultaneous correct source/tool tasks at about26K input each. It remains a private pinned v0.5.1 experiment.
2. **BeeLlama Q8 versus KVarN** supplies a useful smaller-model capacity tradeoff: both correct at four deep requests, compressed cache saves about3.6GiB but was slower. Compression is not automatically the best latency choice.
3. **ExL3** is the attractive low-memory dense27B baseline; **stock MTP** improved the exact-copy workload with extra VRAM. Neither result promises that improvement across every agent workload.
4. **ik_llama** now has a clean two-slot tool/source pass. **Expert caching** makes low GPU use possible here but is too slow to be this machine's first latency choice.
5. DFlash, deeper NInfer, Strata, offload profiles and ternary/planar variants keep their exact mixed or limited outcomes. XeStrata's synthetic smoke check, incompatible Ascend hardware and LittleBit research applicability are not model-quality passes.

The finite requested wave is closed. No further model or cold-start tuning is needed to finish this comparison. Remaining product work is selective integration of worthwhile private candidates into AR's existing reviewed install/load/manual/chat controls, followed by qualification of that integration. Other hardware, all cache codecs, full-window occupancy and arbitrary autonomous coding remain separate claims. No new engine is silently promoted into the installed app.

## Evidence entry points

- [C967: compressed Qwen and real edit/test distinction](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C967/README.md)
- [C968: HyperQwen/Bee and offload admission](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C968/README.md)
- [C969: corrected stock speculation and cleanup](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C969/README.md)
- [ExL3 finite summary](artifacts/maintenance/local-inference-all-candidates-20261011/exl3-finite-summary.json)
- [Completed final queue plan](artifacts/maintenance/local-inference-all-candidates-20261011/remaining-gpu-batch9-plan.json)
- [Original research and exact upstream references](2026-10-11-LOCAL-INFERENCE-NEXT-METHODS-REVIEW.md)

- [C971: expert-cache and prompt lookup](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C971/README.md)
- [C972: final offload/ik evidence](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C972/README.md)

Final handoff: [C973 scope, cleanup, references and next product work](2026-10-11-LOCAL-INFERENCE-FINITE-WAVE-HANDOFF.md). C972 measurements are unchanged.
